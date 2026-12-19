# request_builder.py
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

"""UI-independent HTTP request configuration, formatting, and validation."""

from dataclasses import dataclass, field
import json
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

HTTP_METHODS = (
    'GET',
    'POST',
    'PUT',
    'PATCH',
    'DELETE',
    'HEAD',
    'OPTIONS',
)

BODY_MODES = ('none', 'json', 'raw', 'form', 'multipart')


@dataclass
class KeyValueEntry:
    """A single query parameter or HTTP header row."""

    key: str = ''
    value: str = ''
    enabled: bool = True


@dataclass
class RequestConfig:
    """Represents a configured HTTP request independent of GTK widgets."""

    method: str = 'GET'
    url: str = ''
    params: list[KeyValueEntry] = field(default_factory=list)
    headers: list[KeyValueEntry] = field(default_factory=list)
    body_mode: str = 'none'
    body: str = ''


def build_url_with_params(url: str, params: list[KeyValueEntry]) -> str:
    """Merge enabled query parameters into a URL string."""
    cleaned_url = url.strip()
    if not cleaned_url:
        return ''

    active_params = [
        (entry.key.strip(), entry.value)
        for entry in params
        if entry.enabled and entry.key.strip()
    ]
    if not active_params:
        return cleaned_url

    parts = urlsplit(cleaned_url)
    existing_query = parse_qsl(parts.query, keep_blank_values=True)
    merged_query = existing_query + active_params
    return urlunsplit((
        parts.scheme,
        parts.netloc,
        parts.path,
        urlencode(merged_query),
        parts.fragment,
    ))


def build_headers_dict(headers: list[KeyValueEntry]) -> dict[str, str]:
    """Convert enabled header entries into a dictionary."""
    result: dict[str, str] = {}
    for entry in headers:
        if not entry.enabled:
            continue
        key = entry.key.strip()
        if key:
            result[key] = entry.value.strip()
    return result


def format_json_body(raw_body: str) -> str:
    """Pretty-print a JSON string. Raises json.JSONDecodeError if invalid."""
    parsed = json.loads(raw_body)
    return json.dumps(parsed, indent=2, ensure_ascii=False)


def validate_request(config: RequestConfig) -> list[str]:
    """Validate basic HTTP request fields and return a list of error messages."""
    errors: list[str] = []

    if config.method not in HTTP_METHODS:
        errors.append(f'Unsupported HTTP method: {config.method}')

    url = config.url.strip()
    if not url:
        errors.append('URL is required.')
    else:
        parts = urlsplit(url)
        if parts.scheme not in ('http', 'https'):
            errors.append('URL must start with http:// or https://.')
        elif not parts.netloc:
            errors.append('URL must include a valid host.')

    if config.body_mode not in BODY_MODES:
        errors.append(f'Unsupported body mode: {config.body_mode}')
    elif config.body_mode == 'json' and config.body.strip():
        try:
            json.loads(config.body)
        except json.JSONDecodeError as exc:
            errors.append(f'Invalid JSON body (line {exc.lineno}, column {exc.colno}): {exc.msg}')

    for idx, entry in enumerate(config.headers, start=1):
        if not entry.enabled:
            continue
        key = entry.key.strip()
        if not key and entry.value.strip():
            errors.append(f'Header row {idx} has a value but no name.')
        elif any(ch.isspace() or ch == ':' for ch in key):
            errors.append(f'Header name "{key}" cannot contain spaces or colons.')

    return errors
