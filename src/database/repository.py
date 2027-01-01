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
import logging
from pathlib import Path
import shutil
import sqlite3
import threading
from typing import Any
import uuid

from ..core.request_builder import KeyValueEntry, RequestConfig
from ..core.variables import (
    SECRET_MASK,
    SECRET_VALUE_PREFIX,
    mask_request_fields,
    restore_request_secrets,
    transform_request_secrets,
)
from .connection import connect_database, get_default_db_path
from .models import Collection, Environment, HistoryEntry, SavedRequest

logger = logging.getLogger('reqlab.repository')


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

    def _extract_to_keyring(
        self,
        params: list[KeyValueEntry],
        headers: list[KeyValueEntry],
        body_mode: str,
        body: str,
        label_prefix: str,
        secrets: Any,
        req_id_hint: str | int = 'new',
        mask_on_failure: bool = True,
    ) -> tuple[list[KeyValueEntry], list[KeyValueEntry], str, int]:
        def _store(section: str, key: str, value: str) -> str:
            ref = f'reqfield:{req_id_hint}:{section}:{uuid.uuid4().hex}'
            if secrets is not None and secrets.store_secret(
                ref,
                value,
                label=f'ReqLab {label_prefix} ({section}:{key})',
            ):
                return f'{SECRET_VALUE_PREFIX}{ref}'
            logger.warning('Secret Service unavailable while saving %s field "%s"', section, key)
            return SECRET_MASK if mask_on_failure else value

        return transform_request_secrets(params, headers, body_mode, body, _store)

    def save_request(self, request: SavedRequest, secrets: Any = None) -> SavedRequest:
        cleaned_name = request.name.strip() or f'{request.method} {request.url}'.strip() or 'Untitled Request'
        now = _utc_now()
        save_params = request.params
        save_headers = request.headers
        save_body = request.body
        if secrets is not None:
            save_params, save_headers, save_body, _ = self._extract_to_keyring(
                request.params,
                request.headers,
                request.body_mode,
                request.body,
                label_prefix=cleaned_name,
                secrets=secrets,
                req_id_hint=request.id if request.id is not None else 'new',
                mask_on_failure=True,
            )
        params_json = _serialize_kv(save_params)
        headers_json = _serialize_kv(save_headers)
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
                        save_body,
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
                        save_body,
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

    def get_request(self, request_id: int, secrets: Any = None) -> SavedRequest | None:
        with self._lock:
            row = self._conn.execute(
                'SELECT * FROM requests WHERE id = ?',
                (request_id,),
            ).fetchone()
        if row is None:
            return None
        saved = self._row_to_saved_request(row)
        if secrets is not None:
            r_params, r_headers, r_body = restore_request_secrets(
                saved.params,
                saved.headers,
                saved.body_mode,
                saved.body,
                secrets.get_secret,
            )
            saved.params = r_params
            saved.headers = r_headers
            saved.body = r_body
        return saved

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
        safe_params, safe_headers, safe_body = mask_request_fields(
            config.params,
            config.headers,
            config.body_mode,
            config.body,
        )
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
                    _serialize_kv(safe_params),
                    _serialize_kv(safe_headers),
                    config.body_mode,
                    safe_body,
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
            params=safe_params,
            headers=safe_headers,
            body_mode=config.body_mode,
            body=safe_body,
            auth_config=auth_config or {},
            status_code=status_code,
            elapsed_ms=elapsed_ms,
            size_bytes=size_bytes,
            error_message=error_message,
            executed_at=now,
        )

    def migrate_plaintext_secrets(self, secrets: Any = None) -> dict[str, Any]:
        """Backup-first, idempotent migration masking history and moving request secrets to keyring."""
        history_masked = 0
        requests_migrated = 0
        backup_created = False

        with self._lock:
            hist_rows = self._conn.execute(
                'SELECT id, params_json, headers_json, body_mode, body FROM history'
            ).fetchall()
            hist_updates = []
            for row in hist_rows:
                params = _deserialize_kv(row['params_json'])
                headers = _deserialize_kv(row['headers_json'])
                new_p, new_h, new_b, changed = transform_request_secrets(
                    params,
                    headers,
                    row['body_mode'],
                    row['body'],
                    lambda _s, _k, _v: SECRET_MASK,
                )
                if changed:
                    hist_updates.append((_serialize_kv(new_p), _serialize_kv(new_h), new_b, row['id']))

            req_rows = self._conn.execute(
                'SELECT id, name, params_json, headers_json, body_mode, body FROM requests'
            ).fetchall()
            req_updates = []
            if secrets is not None:
                for row in req_rows:
                    params = _deserialize_kv(row['params_json'])
                    headers = _deserialize_kv(row['headers_json'])
                    new_p, new_h, new_b, changed = self._extract_to_keyring(
                        params,
                        headers,
                        row['body_mode'],
                        row['body'],
                        label_prefix=row['name'],
                        secrets=secrets,
                        req_id_hint=row['id'],
                        mask_on_failure=False,  # Never destroy saved user data if keyring fails
                    )
                    if changed:
                        req_updates.append((_serialize_kv(new_p), _serialize_kv(new_h), new_b, row['id']))

            if hist_updates or req_updates:
                bak_path = self.db_path.with_suffix(self.db_path.suffix + '.bak')
                if self.db_path.exists() and not bak_path.exists():
                    shutil.copy2(self.db_path, bak_path)
                    backup_created = True
                with self._conn:
                    for p_j, h_j, b, row_id in hist_updates:
                        self._conn.execute(
                            'UPDATE history SET params_json = ?, headers_json = ?, body = ? WHERE id = ?',
                            (p_j, h_j, b, row_id),
                        )
                        history_masked += 1
                    for p_j, h_j, b, row_id in req_updates:
                        self._conn.execute(
                            'UPDATE requests SET params_json = ?, headers_json = ?, body = ? WHERE id = ?',
                            (p_j, h_j, b, row_id),
                        )
                        requests_migrated += 1

        return {
            'history_masked': history_masked,
            'requests_migrated': requests_migrated,
            'backup_created': backup_created,
        }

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
