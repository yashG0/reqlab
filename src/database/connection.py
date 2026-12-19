# connection.py
#
# Copyright 2026 Yash Gaurkar
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""SQLite database connection management and schema migrations."""

import logging
import os
from pathlib import Path
import sqlite3

logger = logging.getLogger('reqlab.database')

SCHEMA_VERSION = 2

MIGRATIONS: dict[int, list[str]] = {
    1: [
        """
        CREATE TABLE IF NOT EXISTS collections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            parent_id INTEGER REFERENCES collections(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """,
        """
        CREATE TABLE IF NOT EXISTS requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            collection_id INTEGER REFERENCES collections(id) ON DELETE SET NULL,
            name TEXT NOT NULL,
            method TEXT NOT NULL,
            url TEXT NOT NULL,
            params_json TEXT NOT NULL DEFAULT '[]',
            headers_json TEXT NOT NULL DEFAULT '[]',
            body_mode TEXT NOT NULL DEFAULT 'none',
            body TEXT NOT NULL DEFAULT '',
            auth_config_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """,
        """
        CREATE TABLE IF NOT EXISTS environments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            variables_json TEXT NOT NULL DEFAULT '{}',
            is_active INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """,
        """
        CREATE TABLE IF NOT EXISTS history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            method TEXT NOT NULL,
            url TEXT NOT NULL,
            params_json TEXT NOT NULL DEFAULT '[]',
            headers_json TEXT NOT NULL DEFAULT '[]',
            body_mode TEXT NOT NULL DEFAULT 'none',
            body TEXT NOT NULL DEFAULT '',
            auth_config_json TEXT NOT NULL DEFAULT '{}',
            status_code INTEGER,
            elapsed_ms REAL,
            size_bytes INTEGER,
            error_message TEXT NOT NULL DEFAULT '',
            executed_at TEXT NOT NULL
        );
        """,
        """
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """,
        "CREATE INDEX IF NOT EXISTS idx_requests_collection ON requests(collection_id);",
        "CREATE INDEX IF NOT EXISTS idx_history_executed_at ON history(executed_at DESC);",
    ],
    2: [
        "CREATE INDEX IF NOT EXISTS idx_history_id_desc ON history(id DESC);",
        "CREATE INDEX IF NOT EXISTS idx_history_method_status ON history(method, status_code, id DESC);",
        "CREATE INDEX IF NOT EXISTS idx_requests_collection_name ON requests(collection_id, name COLLATE NOCASE);",
    ],
}


def get_default_db_path() -> Path:
    """Return the XDG data directory path for ReqLab's SQLite database."""
    xdg_data = os.environ.get('XDG_DATA_HOME')
    if xdg_data:
        base_dir = Path(xdg_data)
    else:
        base_dir = Path.home() / '.local' / 'share'
    return base_dir / 'reqlab' / 'reqlab.db'


def connect_database(db_path: str | Path) -> sqlite3.Connection:
    """Open an SQLite connection, enable foreign keys, and run pending migrations."""
    path_str = str(db_path)
    if path_str != ':memory:':
        Path(path_str).parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(path_str, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys = ON;')
    if path_str != ':memory:':
        conn.execute('PRAGMA journal_mode = WAL;')
    conn.execute('PRAGMA synchronous = NORMAL;')
    conn.execute('PRAGMA cache_size = -16000;')
    conn.execute('PRAGMA temp_store = MEMORY;')
    apply_migrations(conn)
    return conn


def apply_migrations(conn: sqlite3.Connection) -> int:
    """Apply any schema migrations newer than the current PRAGMA user_version."""
    current_version = conn.execute('PRAGMA user_version;').fetchone()[0]
    target_version = max(MIGRATIONS.keys(), default=0)

    for version in range(current_version + 1, target_version + 1):
        statements = MIGRATIONS.get(version, [])
        logger.info('Applying database migration v%d', version)
        with conn:
            for sql in statements:
                conn.execute(sql)
            conn.execute(f'PRAGMA user_version = {version};')

    return conn.execute('PRAGMA user_version;').fetchone()[0]
