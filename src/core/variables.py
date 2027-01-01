# variables.py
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

"""UI-independent environment variable substitution and auth resolution."""

import base64
import json
import re
from typing import Any, Callable

from .request_builder import KeyValueEntry, RequestConfig

VARIABLE_PATTERN = re.compile(r'\{\{\s*([A-Za-z0-9_.-]+)\s*\}\}')
AUTH_TYPES = ('none', 'bearer', 'basic', 'api_key')
API_KEY_LOCATIONS = ('header', 'query')
SECRET_MASK = '••••••••'
SECRET_VALUE_PREFIX = '__secret__:'
REDACTED_PLACEHOLDER = '{{REDACTED}}'
SENSITIVE_HEADER_NAMES = frozenset({
    'authorization',
    'proxy-authorization',
    'x-api-key',
    'x-auth-token',
    'cookie',
    'set-cookie',
})
SENSITIVE_FIELD_NAMES = SENSITIVE_HEADER_NAMES | frozenset({
    'api-key',
    'api_key',
    'apikey',
    'password',
    'passwd',
    'token',
    'access_token',
    'refresh_token',
    'id_token',
    'client_secret',
    'secret',
})


def is_sensitive_key(key: str) -> bool:
    """Return True if a header, query parameter, or body field name is sensitive."""
    cleaned = key.strip().lower()
    if not cleaned:
        return False
    return cleaned in SENSITIVE_FIELD_NAMES


def is_secret_value_marker(value: str) -> bool:
    return isinstance(value, str) and value.startswith(SECRET_VALUE_PREFIX)


def is_sensitive_plaintext_header(key: str, value: str) -> bool:
    """Return True if a header looks like a hardcoded secret (not a {{variable}} placeholder)."""
    cleaned_key = key.strip().lower()
    cleaned_val = value.strip()
    if not cleaned_key or not cleaned_val:
        return False
    if cleaned_key not in SENSITIVE_HEADER_NAMES:
        return False
    if cleaned_val in (SECRET_MASK, REDACTED_PLACEHOLDER) or is_secret_value_marker(cleaned_val):
        return False
    return not VARIABLE_PATTERN.search(cleaned_val)


def is_plaintext_secret(key: str, value: Any) -> bool:
    """Return True if a (key, value) pair contains a plaintext sensitive value."""
    if not isinstance(value, str) or not is_sensitive_key(key):
        return False
    cleaned_val = value.strip()
    if not cleaned_val:
        return False
    if cleaned_val in (SECRET_MASK, REDACTED_PLACEHOLDER) or is_secret_value_marker(cleaned_val):
        return False
    return not VARIABLE_PATTERN.search(cleaned_val)


def transform_request_secrets(
    params: list[KeyValueEntry],
    headers: list[KeyValueEntry],
    body_mode: str,
    body: str,
    transform_fn: Callable[[str, str, str], str],
) -> tuple[list[KeyValueEntry], list[KeyValueEntry], str, int]:
    """Apply transform_fn(section, key, value) to every plaintext secret in params, headers, and body.

    Returns (new_params, new_headers, new_body, changed_count).
    """
    changed = 0

    def _transform_kv(section: str, entries: list[KeyValueEntry]) -> list[KeyValueEntry]:
        nonlocal changed
        out: list[KeyValueEntry] = []
        for entry in entries:
            if is_plaintext_secret(entry.key, entry.value):
                new_val = transform_fn(section, entry.key, entry.value)
                if new_val != entry.value:
                    changed += 1
                out.append(KeyValueEntry(entry.key, new_val, entry.enabled))
            else:
                out.append(entry)
        return out

    new_params = _transform_kv('param', params)
    new_headers = _transform_kv('header', headers)
    new_body = body

    if body and body_mode == 'json':
        try:
            parsed = json.loads(body)

            def _walk(obj: Any, path_prefix: str) -> Any:
                nonlocal changed
                if isinstance(obj, dict):
                    res = {}
                    for k, v in obj.items():
                        full_key = f'{path_prefix}.{k}' if path_prefix else str(k)
                        if is_plaintext_secret(str(k), v):
                            new_v = transform_fn('body', full_key, v)
                            if new_v != v:
                                changed += 1
                            res[k] = new_v
                        else:
                            res[k] = _walk(v, full_key)
                    return res
                if isinstance(obj, list):
                    return [_walk(item, f'{path_prefix}.{i}') for i, item in enumerate(obj)]
                return obj

            before = changed
            walked = _walk(parsed, '')
            if changed > before:
                new_body = json.dumps(walked, indent=2, ensure_ascii=False)
        except json.JSONDecodeError:
            pass
    elif body and body_mode in ('form', 'multipart'):
        lines_out: list[str] = []
        for line in body.splitlines():
            if '=' not in line:
                lines_out.append(line)
                continue
            k, v = line.split('=', 1)
            key_s = k.strip()
            val_s = v.strip()
            if is_plaintext_secret(key_s, val_s) and not val_s.startswith('@'):
                new_v = transform_fn('body', key_s, val_s)
                if new_v != val_s:
                    changed += 1
                lines_out.append(f'{k}={new_v}')
            else:
                lines_out.append(line)
        new_body = '\n'.join(lines_out)

    return new_params, new_headers, new_body, changed


def mask_request_fields(
    params: list[KeyValueEntry],
    headers: list[KeyValueEntry],
    body_mode: str,
    body: str,
) -> tuple[list[KeyValueEntry], list[KeyValueEntry], str]:
    """Mask all plaintext sensitive values with SECRET_MASK (safe for history SQLite rows)."""
    new_params, new_headers, new_body, _ = transform_request_secrets(
        params,
        headers,
        body_mode,
        body,
        lambda _section, _key, _val: SECRET_MASK,
    )
    return new_params, new_headers, new_body


def redact_request_fields(
    params: list[KeyValueEntry],
    headers: list[KeyValueEntry],
    body_mode: str,
    body: str,
) -> tuple[list[KeyValueEntry], list[KeyValueEntry], str]:
    """Redact plaintext sensitive values and __secret__:<ref> markers with {{REDACTED}}."""
    new_params, new_headers, new_body, _ = transform_request_secrets(
        params,
        headers,
        body_mode,
        body,
        lambda _section, _key, _val: REDACTED_PLACEHOLDER,
    )
    if SECRET_VALUE_PREFIX in ''.join(e.value for e in new_params + new_headers) + new_body:
        new_params, new_headers, new_body = restore_request_secrets(
            new_params,
            new_headers,
            body_mode,
            new_body,
            lambda _ref: REDACTED_PLACEHOLDER,
        )
    return new_params, new_headers, new_body


def restore_request_secrets(
    params: list[KeyValueEntry],
    headers: list[KeyValueEntry],
    body_mode: str,
    body: str,
    secret_lookup: Callable[[str], str | None],
) -> tuple[list[KeyValueEntry], list[KeyValueEntry], str]:
    """Replace any __secret__:<ref> markers back with values from secret_lookup."""
    def _resolve_val(raw_val: str) -> str:
        if is_secret_value_marker(raw_val):
            ref = raw_val[len(SECRET_VALUE_PREFIX):]
            looked = secret_lookup(ref)
            return looked if looked is not None else ''
        return raw_val

    new_params = [KeyValueEntry(e.key, _resolve_val(e.value), e.enabled) for e in params]
    new_headers = [KeyValueEntry(e.key, _resolve_val(e.value), e.enabled) for e in headers]
    new_body = body

    if body and body_mode == 'json':
        try:
            parsed = json.loads(body)

            def _walk(obj: Any) -> Any:
                if isinstance(obj, dict):
                    return {k: _walk(v) for k, v in obj.items()}
                if isinstance(obj, list):
                    return [_walk(item) for item in obj]
                if isinstance(obj, str) and is_secret_value_marker(obj):
                    return _resolve_val(obj)
                return obj

            if SECRET_VALUE_PREFIX in body:
                new_body = json.dumps(_walk(parsed), indent=2, ensure_ascii=False)
        except json.JSONDecodeError:
            pass
    elif body and body_mode in ('form', 'multipart') and SECRET_VALUE_PREFIX in body:
        lines_out: list[str] = []
        for line in body.splitlines():
            if '=' not in line:
                lines_out.append(line)
                continue
            k, v = line.split('=', 1)
            val_s = v.strip()
            if is_secret_value_marker(val_s):
                lines_out.append(f'{k}={_resolve_val(val_s)}')
            else:
                lines_out.append(line)
        new_body = '\n'.join(lines_out)

    return new_params, new_headers, new_body


def substitute_variables(text: str, variables: dict[str, str]) -> str:
    """Replace {{var}} placeholders with matching environment variable values."""
    if not text or not variables:
        return text

    def replacer(match: re.Match[str]) -> str:
        name = match.group(1)
        return variables[name] if name in variables else match.group(0)

    return VARIABLE_PATTERN.sub(replacer, text)


def find_unresolved_variables(text: str, variables: dict[str, str]) -> list[str]:
    """Return unique variable names referenced in text that are missing from variables."""
    if not text:
        return []
    missing: list[str] = []
    for match in VARIABLE_PATTERN.finditer(text):
        name = match.group(1)
        if name not in variables and name not in missing:
            missing.append(name)
    return missing


def resolve_request_config(config: RequestConfig, variables: dict[str, str]) -> RequestConfig:
    """Return a copy of RequestConfig with {{var}} substituted in URL, params, headers, and body."""
    return RequestConfig(
        method=config.method,
        url=substitute_variables(config.url, variables),
        params=[
            KeyValueEntry(
                key=substitute_variables(p.key, variables),
                value=substitute_variables(p.value, variables),
                enabled=p.enabled,
            )
            for p in config.params
        ],
        headers=[
            KeyValueEntry(
                key=substitute_variables(h.key, variables),
                value=substitute_variables(h.value, variables),
                enabled=h.enabled,
            )
            for h in config.headers
        ],
        body_mode=config.body_mode,
        body=substitute_variables(config.body, variables),
    )


def mask_secret_value(value: str) -> str:
    """Mask sensitive credential values for safe previews and logs."""
    return SECRET_MASK if value else ''


def apply_auth_to_config(
    config: RequestConfig,
    auth_config: dict[str, Any],
    secret_lookup: Callable[[str], str | None] | None = None,
) -> RequestConfig:
    """Apply authentication configuration to a copy of RequestConfig.

    Secrets are resolved either from `secret_lookup(secret_ref)` or from transient
    in-memory fields (`_secret_value`, `_password`). Non-secret auth dicts persisted
    in SQLite should only store `secret_ref` keys.
    """
    auth_type = auth_config.get('type', 'none')
    params = [KeyValueEntry(p.key, p.value, p.enabled) for p in config.params]
    headers = [KeyValueEntry(h.key, h.value, h.enabled) for h in config.headers]

    def resolve_secret(ref_field: str, transient_field: str) -> str:
        transient = auth_config.get(transient_field)
        if transient:
            return str(transient)
        ref = auth_config.get(ref_field)
        if ref and secret_lookup is not None:
            found = secret_lookup(str(ref))
            if found is not None:
                return found
        return ''

    if auth_type == 'bearer':
        token = resolve_secret('secret_ref', '_token')
        if token:
            headers = [h for h in headers if h.key.strip().lower() != 'authorization']
            headers.append(KeyValueEntry('Authorization', f'Bearer {token}', True))

    elif auth_type == 'basic':
        username = str(auth_config.get('username', ''))
        password = resolve_secret('secret_ref', '_password')
        if username or password:
            raw = f'{username}:{password}'.encode('utf-8')
            encoded = base64.b64encode(raw).decode('ascii')
            headers = [h for h in headers if h.key.strip().lower() != 'authorization']
            headers.append(KeyValueEntry('Authorization', f'Basic {encoded}', True))

    elif auth_type == 'api_key':
        key_name = str(auth_config.get('key_name', '')).strip()
        key_value = resolve_secret('secret_ref', '_api_key')
        location = auth_config.get('location', 'header')
        if key_name and key_value:
            if location == 'query':
                params = [p for p in params if p.key.strip() != key_name]
                params.append(KeyValueEntry(key_name, key_value, True))
            else:
                headers = [h for h in headers if h.key.strip().lower() != key_name.lower()]
                headers.append(KeyValueEntry(key_name, key_value, True))

    return RequestConfig(
        method=config.method,
        url=config.url,
        params=params,
        headers=headers,
        body_mode=config.body_mode,
        body=config.body,
    )
