# repository.py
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

"""Thread-safe SQLite repository for collections, saved requests, and history."""

from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import threading
from typing import Any

from ..core.request_builder import KeyValueEntry, RequestConfig
from .connection import connect_database, get_default_db_path
from .models import Collection, Environment, HistoryEntry, SavedRequest


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _serialize_kv(entries: list[KeyValueEntry]) -> str:
    return json.dumps(
        [{'key': e.key, 'value': e.value, 'enabled': e.enabled} for e in entries],
        ensure_ascii=False,
    )


def _deserialize_kv(raw: str) -> list[KeyValueEntry]:
    try:
        items = json.loads(raw) if raw else []
    except json.JSONDecodeError:
        return []
    result: list[KeyValueEntry] = []
    for item in items:
        if isinstance(item, dict):
            result.append(
                KeyValueEntry(
                    key=str(item.get('key', '')),
                    value=str(item.get('value', '')),
                    enabled=bool(item.get('enabled', True)),
                )
            )
    return result


def _serialize_dict(data: dict[str, Any]) -> str:
    return json.dumps(data or {}, ensure_ascii=False)


def _deserialize_dict(raw: str) -> dict[str, Any]:
    try:
        parsed = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


class ReqLabRepository:
    """High-level persistence API backed by SQLite."""

    def __init__(self, db_path: str | Path | None = None):
        self.db_path = get_default_db_path() if db_path is None else Path(db_path)
        self._lock = threading.Lock()
        self._conn = connect_database(self.db_path)

    def close(self):
        with self._lock:
            self._conn.close()

    def schema_version(self) -> int:
        with self._lock:
            return self._conn.execute('PRAGMA user_version;').fetchone()[0]

    # --- Collections & folders ---

    def create_collection(self, name: str, parent_id: int | None = None) -> Collection:
        cleaned = name.strip()
        if not cleaned:
            raise ValueError('Collection name cannot be empty.')
        now = _utc_now()
        with self._lock, self._conn:
            cursor = self._conn.execute(
                """
                INSERT INTO collections (name, parent_id, created_at, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (cleaned, parent_id, now, now),
            )
            col_id = int(cursor.lastrowid)
        return Collection(id=col_id, name=cleaned, parent_id=parent_id, created_at=now, updated_at=now)

    def list_collections(self) -> list[Collection]:
        with self._lock:
            rows = self._conn.execute(
                'SELECT id, name, parent_id, created_at, updated_at FROM collections ORDER BY name COLLATE NOCASE'
            ).fetchall()
        return [
            Collection(
                id=row['id'],
                name=row['name'],
                parent_id=row['parent_id'],
                created_at=row['created_at'],
                updated_at=row['updated_at'],
            )
            for row in rows
        ]

    def rename_collection(self, collection_id: int, new_name: str) -> None:
        cleaned = new_name.strip()
        if not cleaned:
            raise ValueError('Collection name cannot be empty.')
        with self._lock, self._conn:
            self._conn.execute(
                'UPDATE collections SET name = ?, updated_at = ? WHERE id = ?',
                (cleaned, _utc_now(), collection_id),
            )

    def delete_collection(self, collection_id: int) -> None:
        with self._lock, self._conn:
            self._conn.execute('DELETE FROM collections WHERE id = ?', (collection_id,))

    # --- Saved requests ---

    def _row_to_saved_request(self, row: sqlite3.Row) -> SavedRequest:
        return SavedRequest(
            id=row['id'],
            collection_id=row['collection_id'],
            name=row['name'],
            method=row['method'],
            url=row['url'],
            params=_deserialize_kv(row['params_json']),
            headers=_deserialize_kv(row['headers_json']),
            body_mode=row['body_mode'],
            body=row['body'],
            auth_config=_deserialize_dict(row['auth_config_json']),
            created_at=row['created_at'],
            updated_at=row['updated_at'],
        )

    def save_request(self, request: SavedRequest) -> SavedRequest:
        cleaned_name = request.name.strip() or f'{request.method} {request.url}'.strip() or 'Untitled Request'
        now = _utc_now()
        params_json = _serialize_kv(request.params)
        headers_json = _serialize_kv(request.headers)
        auth_json = _serialize_dict(request.auth_config)

        with self._lock, self._conn:
            if request.id is None:
                cursor = self._conn.execute(
                    """
                    INSERT INTO requests (
                        collection_id, name, method, url,
                        params_json, headers_json, body_mode, body,
                        auth_config_json, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        request.collection_id,
                        cleaned_name,
                        request.method,
                        request.url,
                        params_json,
                        headers_json,
                        request.body_mode,
                        request.body,
                        auth_json,
                        now,
                        now,
                    ),
                )
                req_id = int(cursor.lastrowid)
                created_at = now
            else:
                req_id = request.id
                self._conn.execute(
                    """
                    UPDATE requests
                    SET collection_id = ?, name = ?, method = ?, url = ?,
                        params_json = ?, headers_json = ?, body_mode = ?, body = ?,
                        auth_config_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        request.collection_id,
                        cleaned_name,
                        request.method,
                        request.url,
                        params_json,
                        headers_json,
                        request.body_mode,
                        request.body,
                        auth_json,
                        now,
                        req_id,
                    ),
                )
                created_at = request.created_at or now

        return SavedRequest(
            id=req_id,
            collection_id=request.collection_id,
            name=cleaned_name,
            method=request.method,
            url=request.url,
            params=request.params,
            headers=request.headers,
            body_mode=request.body_mode,
            body=request.body,
            auth_config=request.auth_config,
            created_at=created_at,
            updated_at=now,
        )

    def get_request(self, request_id: int) -> SavedRequest | None:
        with self._lock:
            row = self._conn.execute(
                'SELECT * FROM requests WHERE id = ?',
                (request_id,),
            ).fetchone()
        return None if row is None else self._row_to_saved_request(row)

    def list_request_summaries(
        self,
        collection_id: int | None = None,
        ungrouped_only: bool = False,
    ) -> list[SavedRequest]:
        """Load lightweight request rows without body/params/headers blobs."""
        cols = 'id, collection_id, name, method, url, body_mode, created_at, updated_at'
        with self._lock:
            if ungrouped_only:
                rows = self._conn.execute(
                    f'SELECT {cols} FROM requests WHERE collection_id IS NULL ORDER BY updated_at DESC'
                ).fetchall()
            elif collection_id is not None:
                rows = self._conn.execute(
                    f'SELECT {cols} FROM requests WHERE collection_id = ? ORDER BY name COLLATE NOCASE',
                    (collection_id,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    f'SELECT {cols} FROM requests ORDER BY updated_at DESC'
                ).fetchall()
        return [
            SavedRequest(
                id=row['id'],
                collection_id=row['collection_id'],
                name=row['name'],
                method=row['method'],
                url=row['url'],
                body_mode=row['body_mode'],
                created_at=row['created_at'],
                updated_at=row['updated_at'],
            )
            for row in rows
        ]

    def list_requests(self, collection_id: int | None = None, ungrouped_only: bool = False) -> list[SavedRequest]:
        with self._lock:
            if ungrouped_only:
                rows = self._conn.execute(
                    'SELECT * FROM requests WHERE collection_id IS NULL ORDER BY updated_at DESC'
                ).fetchall()
            elif collection_id is not None:
                rows = self._conn.execute(
                    'SELECT * FROM requests WHERE collection_id = ? ORDER BY name COLLATE NOCASE',
                    (collection_id,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    'SELECT * FROM requests ORDER BY updated_at DESC'
                ).fetchall()
        return [self._row_to_saved_request(row) for row in rows]

    def rename_request(self, request_id: int, new_name: str) -> None:
        cleaned = new_name.strip()
        if not cleaned:
            raise ValueError('Request name cannot be empty.')
        with self._lock, self._conn:
            self._conn.execute(
                'UPDATE requests SET name = ?, updated_at = ? WHERE id = ?',
                (cleaned, _utc_now(), request_id),
            )

    def duplicate_request(self, request_id: int) -> SavedRequest | None:
        original = self.get_request(request_id)
        if original is None:
            return None
        copy_req = SavedRequest(
            id=None,
            collection_id=original.collection_id,
            name=f'{original.name} (Copy)',
            method=original.method,
            url=original.url,
            params=[KeyValueEntry(p.key, p.value, p.enabled) for p in original.params],
            headers=[KeyValueEntry(h.key, h.value, h.enabled) for h in original.headers],
            body_mode=original.body_mode,
            body=original.body,
            auth_config=dict(original.auth_config),
        )
        return self.save_request(copy_req)

    def delete_request(self, request_id: int) -> None:
        with self._lock, self._conn:
            self._conn.execute('DELETE FROM requests WHERE id = ?', (request_id,))

    # --- Request history ---

    def record_history(
        self,
        config: RequestConfig,
        status_code: int | None = None,
        elapsed_ms: float | None = None,
        size_bytes: int | None = None,
        error_message: str = '',
        auth_config: dict[str, Any] | None = None,
    ) -> HistoryEntry:
        now = _utc_now()
        with self._lock, self._conn:
            cursor = self._conn.execute(
                """
                INSERT INTO history (
                    method, url, params_json, headers_json,
                    body_mode, body, auth_config_json,
                    status_code, elapsed_ms, size_bytes, error_message, executed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    config.method,
                    config.url,
                    _serialize_kv(config.params),
                    _serialize_kv(config.headers),
                    config.body_mode,
                    config.body,
                    _serialize_dict(auth_config or {}),
                    status_code,
                    elapsed_ms,
                    size_bytes,
                    error_message,
                    now,
                ),
            )
            entry_id = int(cursor.lastrowid)
        return HistoryEntry(
            id=entry_id,
            method=config.method,
            url=config.url,
            params=config.params,
            headers=config.headers,
            body_mode=config.body_mode,
            body=config.body,
            auth_config=auth_config or {},
            status_code=status_code,
            elapsed_ms=elapsed_ms,
            size_bytes=size_bytes,
            error_message=error_message,
            executed_at=now,
        )

    def list_history(self, limit: int = 100, before_id: int | None = None) -> list[HistoryEntry]:
        with self._lock:
            if before_id is not None:
                rows = self._conn.execute(
                    'SELECT * FROM history WHERE id < ? ORDER BY id DESC LIMIT ?',
                    (before_id, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    'SELECT * FROM history ORDER BY id DESC LIMIT ?',
                    (limit,),
                ).fetchall()
        return [
            HistoryEntry(
                id=row['id'],
                method=row['method'],
                url=row['url'],
                params=_deserialize_kv(row['params_json']),
                headers=_deserialize_kv(row['headers_json']),
                body_mode=row['body_mode'],
                body=row['body'],
                auth_config=_deserialize_dict(row['auth_config_json']),
                status_code=row['status_code'],
                elapsed_ms=row['elapsed_ms'],
                size_bytes=row['size_bytes'],
                error_message=row['error_message'],
                executed_at=row['executed_at'],
            )
            for row in rows
        ]

    def delete_history_entry(self, entry_id: int) -> None:
        with self._lock, self._conn:
            self._conn.execute('DELETE FROM history WHERE id = ?', (entry_id,))

    def prune_history(self, keep: int = 1000) -> int:
        """Delete oldest history entries beyond `keep` rows. Returns deleted count."""
        if keep <= 0:
            return 0
        with self._lock, self._conn:
            cursor = self._conn.execute(
                """
                DELETE FROM history
                WHERE id NOT IN (
                    SELECT id FROM history ORDER BY id DESC LIMIT ?
                )
                """,
                (keep,),
            )
            return cursor.rowcount

    def clear_history(self) -> None:
        with self._lock, self._conn:
            self._conn.execute('DELETE FROM history')

    # --- Environments ---

    def _row_to_environment(self, row: sqlite3.Row) -> Environment:
        raw_vars = _deserialize_dict(row['variables_json'])
        return Environment(
            id=row['id'],
            name=row['name'],
            variables={str(k): str(v) for k, v in raw_vars.items()},
            is_active=bool(row['is_active']),
            created_at=row['created_at'],
            updated_at=row['updated_at'],
        )

    def create_environment(self, name: str, variables: dict[str, str] | None = None) -> Environment:
        cleaned = name.strip()
        if not cleaned:
            raise ValueError('Environment name cannot be empty.')
        now = _utc_now()
        vars_dict = {str(k).strip(): str(v) for k, v in (variables or {}).items() if str(k).strip()}
        with self._lock, self._conn:
            cursor = self._conn.execute(
                """
                INSERT INTO environments (name, variables_json, is_active, created_at, updated_at)
                VALUES (?, ?, 0, ?, ?)
                """,
                (cleaned, _serialize_dict(vars_dict), now, now),
            )
            env_id = int(cursor.lastrowid)
        return Environment(
            id=env_id,
            name=cleaned,
            variables=vars_dict,
            is_active=False,
            created_at=now,
            updated_at=now,
        )

    def list_environments(self) -> list[Environment]:
        with self._lock:
            rows = self._conn.execute(
                'SELECT * FROM environments ORDER BY name COLLATE NOCASE'
            ).fetchall()
        return [self._row_to_environment(row) for row in rows]

    def update_environment(self, env_id: int, name: str, variables: dict[str, str]) -> None:
        cleaned = name.strip()
        if not cleaned:
            raise ValueError('Environment name cannot be empty.')
        vars_dict = {str(k).strip(): str(v) for k, v in variables.items() if str(k).strip()}
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE environments
                SET name = ?, variables_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (cleaned, _serialize_dict(vars_dict), _utc_now(), env_id),
            )

    def delete_environment(self, env_id: int) -> None:
        with self._lock, self._conn:
            self._conn.execute('DELETE FROM environments WHERE id = ?', (env_id,))

    def set_active_environment(self, env_id: int | None) -> None:
        with self._lock, self._conn:
            self._conn.execute('UPDATE environments SET is_active = 0')
            if env_id is not None:
                self._conn.execute(
                    'UPDATE environments SET is_active = 1 WHERE id = ?',
                    (env_id,),
                )

    def get_active_environment(self) -> Environment | None:
        with self._lock:
            row = self._conn.execute(
                'SELECT * FROM environments WHERE is_active = 1 LIMIT 1'
            ).fetchone()
        return None if row is None else self._row_to_environment(row)
