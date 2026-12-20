# export_service.py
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

"""Import and export services for cURL commands and API collections."""

import base64
import json
import shlex
from typing import Any

from ..core.request_builder import (
    HTTP_METHODS,
    KeyValueEntry,
    RequestConfig,
    build_headers_dict,
    build_url_with_params,
)
from ..core.variables import is_sensitive_plaintext_header
from ..database.models import Collection, SavedRequest


def parse_curl(command: str) -> RequestConfig:
    """Parse a cURL command string into a RequestConfig."""
    cleaned = command.replace('\\\n', ' ').replace('\\\r\n', ' ').strip()
    if not cleaned:
        raise ValueError('cURL command is empty.')

    tokens = shlex.split(cleaned)
    if not tokens:
        raise ValueError('cURL command is empty.')
    if tokens[0] == 'curl':
        tokens = tokens[1:]

    method: str | None = None
    url = ''
    headers: list[KeyValueEntry] = []
    data_parts: list[str] = []

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in ('-X', '--request') and i + 1 < len(tokens):
            method = tokens[i + 1].upper()
            i += 2
        elif tok in ('-H', '--header') and i + 1 < len(tokens):
            raw_header = tokens[i + 1]
            if ':' in raw_header:
                k, v = raw_header.split(':', 1)
                headers.append(KeyValueEntry(k.strip(), v.strip(), True))
            i += 2
        elif tok in ('-d', '--data', '--data-raw', '--data-binary', '--data-urlencode') and i + 1 < len(tokens):
            data_parts.append(tokens[i + 1])
            i += 2
        elif tok in ('-u', '--user') and i + 1 < len(tokens):
            encoded = base64.b64encode(tokens[i + 1].encode('utf-8')).decode('ascii')
            headers.append(KeyValueEntry('Authorization', f'Basic {encoded}', True))
            i += 2
        elif tok in ('-I', '--head'):
            method = 'HEAD'
            i += 1
        elif tok == '--url' and i + 1 < len(tokens):
            url = tokens[i + 1]
            i += 2
        elif tok.startswith('http://') or tok.startswith('https://'):
            url = tok
            i += 1
        else:
            i += 1

    if not url:
        raise ValueError('No URL found in cURL command.')

    body = '&'.join(data_parts) if len(data_parts) > 1 else (data_parts[0] if data_parts else '')
    if method is None:
        method = 'POST' if body else 'GET'
    if method not in HTTP_METHODS:
        method = 'GET'

    body_mode = 'none'
    if body:
        has_json_ct = any(
            h.key.lower() == 'content-type' and 'json' in h.value.lower()
            for h in headers
        )
        if has_json_ct:
            body_mode = 'json'
        else:
            try:
                parsed = json.loads(body)
                body_mode = 'json' if isinstance(parsed, (dict, list)) else 'raw'
            except json.JSONDecodeError:
                body_mode = 'raw'

    return RequestConfig(
        method=method,
        url=url,
        headers=headers,
        body_mode=body_mode,
        body=body,
    )


def export_request_to_curl(config: RequestConfig) -> str:
    """Export a RequestConfig as a shell-safe cURL command."""
    parts = ['curl', '-X', config.method]
    url = build_url_with_params(config.url, config.params)
    parts.append(shlex.quote(url))

    for key, value in build_headers_dict(config.headers).items():
        parts.extend(['-H', shlex.quote(f'{key}: {value}')])

    if config.body_mode != 'none' and config.body:
        parts.extend(['-d', shlex.quote(config.body)])

    return ' '.join(parts)


def export_collection_json(
    collections: list[Collection],
    requests: list[SavedRequest],
    redact_sensitive: bool = True,
) -> str:
    """Serialize collections and saved requests into ReqLab's JSON export format."""
    def _export_header(h) -> dict[str, Any]:
        value = h.value
        if redact_sensitive and is_sensitive_plaintext_header(h.key, h.value):
            value = '{{REDACTED}}'
        return {'key': h.key, 'value': value, 'enabled': h.enabled}

    payload = {
        'format': 'reqlab-collection',
        'version': 1,
        'collections': [
            {
                'id': col.id,
                'name': col.name,
                'parent_id': col.parent_id,
            }
            for col in collections
        ],
        'requests': [
            {
                'name': req.name,
                'collection_id': req.collection_id,
                'method': req.method,
                'url': req.url,
                'params': [
                    {'key': p.key, 'value': p.value, 'enabled': p.enabled}
                    for p in req.params
                ],
                'headers': [_export_header(h) for h in req.headers],
                'body_mode': req.body_mode,
                'body': req.body,
            }
            for req in requests
        ],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


def _import_postman_items(
    items: list[dict[str, Any]],
    collection_name: str,
    out_requests: list[dict[str, Any]],
):
    for item in items:
        if not isinstance(item, dict):
            continue
        if 'item' in item and isinstance(item['item'], list):
            _import_postman_items(item['item'], collection_name, out_requests)
            continue
        req = item.get('request')
        if not isinstance(req, dict):
            continue
        method = str(req.get('method', 'GET')).upper()
        if method not in HTTP_METHODS:
            method = 'GET'

        raw_url = req.get('url', '')
        if isinstance(raw_url, dict):
            url = str(raw_url.get('raw', ''))
        else:
            url = str(raw_url)

        headers = []
        for h in req.get('header', []):
            if isinstance(h, dict) and h.get('key'):
                headers.append({
                    'key': str(h.get('key', '')),
                    'value': str(h.get('value', '')),
                    'enabled': not bool(h.get('disabled', False)),
                })

        body_mode = 'none'
        body_text = ''
        raw_body = req.get('body')
        if isinstance(raw_body, dict):
            mode = raw_body.get('mode')
            if mode == 'raw' and raw_body.get('raw'):
                body_text = str(raw_body['raw'])
                try:
                    parsed = json.loads(body_text)
                    body_mode = 'json' if isinstance(parsed, (dict, list)) else 'raw'
                except json.JSONDecodeError:
                    body_mode = 'raw'
            elif mode == 'urlencoded' and isinstance(raw_body.get('urlencoded'), list):
                body_mode = 'form'
                body_text = '\n'.join(
                    f"{entry.get('key', '')}={entry.get('value', '')}"
                    for entry in raw_body['urlencoded']
                    if isinstance(entry, dict) and entry.get('key')
                )

        out_requests.append({
            'collection_name': collection_name,
            'name': str(item.get('name', f'{method} {url}')),
            'method': method,
            'url': url,
            'params': [],
            'headers': headers,
            'body_mode': body_mode,
            'body': body_text,
        })


def import_collection_json(raw_json: str) -> tuple[list[str], list[dict[str, Any]]]:
    """Parse ReqLab native JSON or Postman Collection v2.1 JSON.

    Returns (collection_names, request_dicts).
    """
    data = json.loads(raw_json)
    if not isinstance(data, dict):
        raise ValueError('Collection JSON must be an object.')

    # ReqLab native format
    if data.get('format') == 'reqlab-collection':
        col_id_to_name: dict[Any, str] = {}
        col_names: list[str] = []
        for col in data.get('collections', []):
            if isinstance(col, dict) and col.get('name'):
                name = str(col['name'])
                col_names.append(name)
                col_id_to_name[col.get('id')] = name

        requests: list[dict[str, Any]] = []
        for req in data.get('requests', []):
            if not isinstance(req, dict):
                continue
            requests.append({
                'collection_name': col_id_to_name.get(req.get('collection_id')),
                'name': str(req.get('name', 'Imported Request')),
                'method': str(req.get('method', 'GET')).upper(),
                'url': str(req.get('url', '')),
                'params': list(req.get('params', [])),
                'headers': list(req.get('headers', [])),
                'body_mode': str(req.get('body_mode', 'none')),
                'body': str(req.get('body', '')),
            })
        return col_names, requests

    # Postman Collection v2.x format
    info = data.get('info')
    if isinstance(info, dict) and isinstance(data.get('item'), list):
        col_name = str(info.get('name', 'Imported Collection'))
        requests = []
        _import_postman_items(data['item'], col_name, requests)
        return [col_name], requests

    raise ValueError('Unsupported collection format. Expected ReqLab JSON or Postman Collection v2.1.')
