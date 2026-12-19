#!/usr/bin/env python3
"""Seed a COPY of the ReqLab SQLite DB with 10k requests and 100k history rows."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.database.connection import connect_database  # noqa: E402


def seed(db_path: Path, n_collections: int = 50, n_requests: int = 10_000, n_history: int = 100_000):
    if db_path.exists():
        db_path.unlink()
    conn = connect_database(db_path)
    t0 = time.perf_counter()
    now = datetime.now(timezone.utc)

    with conn:
        cols = [
            (f'Collection {i}', None, now.isoformat(timespec='seconds'), now.isoformat(timespec='seconds'))
            for i in range(n_collections)
        ]
        conn.executemany(
            'INSERT INTO collections (name, parent_id, created_at, updated_at) VALUES (?, ?, ?, ?)',
            cols,
        )
        col_ids = [r[0] for r in conn.execute('SELECT id FROM collections').fetchall()]

        reqs = []
        methods = ('GET', 'POST', 'PUT', 'PATCH', 'DELETE')
        for i in range(n_requests):
            m = methods[i % len(methods)]
            cid = col_ids[i % len(col_ids)]
            ts = (now - timedelta(minutes=i % 10000)).isoformat(timespec='seconds')
            reqs.append((
                cid,
                f'Request {i}',
                m,
                f'https://api.example.com/v1/resource/{i}',
                '[]',
                '[]',
                'none',
                '',
                '{}',
                ts,
                ts,
            ))
        conn.executemany(
            """
            INSERT INTO requests (
                collection_id, name, method, url, params_json, headers_json,
                body_mode, body, auth_config_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            reqs,
        )

        statuses = (200, 200, 200, 201, 404, 500)
        hist = []
        for i in range(n_history):
            m = methods[i % len(methods)]
            sc = statuses[i % len(statuses)]
            ts = (now - timedelta(seconds=i * 30)).isoformat(timespec='seconds')
            hist.append((
                m,
                f'https://api.example.com/v1/items/{i % 500}',
                '[]',
                '[]',
                'none',
                '',
                '{}',
                sc,
                40.0 + (i % 400),
                512 + (i % 4096),
                '',
                ts,
            ))
        conn.executemany(
            """
            INSERT INTO history (
                method, url, params_json, headers_json, body_mode, body,
                auth_config_json, status_code, elapsed_ms, size_bytes,
                error_message, executed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            hist,
        )

    elapsed = (time.perf_counter() - t0) * 1000.0
    conn.close()
    size_mb = db_path.stat().st_size / (1024 * 1024)
    print(f'Seeded {db_path}: {n_collections} cols, {n_requests} reqs, {n_history} history ({size_mb:.1f} MB) in {elapsed:.1f} ms')


if __name__ == '__main__':
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('/tmp/reqlab-perf.db')
    seed(target)
