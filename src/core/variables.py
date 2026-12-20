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
import re
from typing import Any, Callable

from .request_builder import KeyValueEntry, RequestConfig

VARIABLE_PATTERN = re.compile(r'\{\{\s*([A-Za-z0-9_.-]+)\s*\}\}')
AUTH_TYPES = ('none', 'bearer', 'basic', 'api_key')
API_KEY_LOCATIONS = ('header', 'query')
SECRET_MASK = '••••••••'
SENSITIVE_HEADER_NAMES = frozenset({
    'authorization',
    'proxy-authorization',
    'x-api-key',
    'x-auth-token',
    'cookie',
    'set-cookie',
})


def is_sensitive_plaintext_header(key: str, value: str) -> bool:
    """Return True if a header looks like a hardcoded secret (not a {{variable}} placeholder)."""
    cleaned_key = key.strip().lower()
    cleaned_val = value.strip()
    if not cleaned_key or not cleaned_val:
        return False
    if cleaned_key not in SENSITIVE_HEADER_NAMES:
        return False
    # If the entire value is (or references) a template variable, it is not plaintext.
    return not VARIABLE_PATTERN.search(cleaned_val)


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
