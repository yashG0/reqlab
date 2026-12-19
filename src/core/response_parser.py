# response_parser.py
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

"""UI-independent HTTP response parsing, formatting, and size guards."""

from dataclasses import dataclass
import json

from .http_client import ResponseData

MAX_PREVIEW_BYTES = 512 * 1024  # 512 KB

BINARY_CONTENT_PREFIXES = (
    'image/',
    'audio/',
    'video/',
    'font/',
    'application/octet-stream',
    'application/pdf',
    'application/zip',
    'application/gzip',
    'application/x-tar',
    'application/wasm',
)


@dataclass
class ParsedResponse:
    """Processed response ready for safe display in a UI widget."""

    status_code: int
    reason_phrase: str
    headers: list[tuple[str, str]]
    formatted_body: str
    raw_body: str
    is_json: bool
    is_binary: bool
    is_truncated: bool
    size_display: str
    duration_display: str
    notice: str = ''


def format_size(size_bytes: int) -> str:
    """Format byte counts into a compact human-readable string."""
    if size_bytes < 1024:
        return f'{size_bytes} B'
    if size_bytes < 1024 * 1024:
        return f'{size_bytes / 1024:.1f} KB'
    return f'{size_bytes / (1024 * 1024):.2f} MB'


def format_duration(elapsed_ms: float) -> str:
    """Format response duration in ms or seconds."""
    if elapsed_ms < 1000.0:
        return f'{elapsed_ms:.0f} ms'
    return f'{elapsed_ms / 1000.0:.2f} s'


def is_binary_response(content_type: str, body_bytes: bytes) -> bool:
    """Return True if the response looks like binary/non-text data."""
    lowered = content_type.lower().split(';', 1)[0].strip()
    if any(lowered.startswith(prefix) for prefix in BINARY_CONTENT_PREFIXES):
        return True
    sample = body_bytes[:4096]
    return b'\x00' in sample


def _looks_like_json(content_type: str, text: str) -> bool:
    lowered = content_type.lower()
    if 'json' in lowered:
        return True
    stripped = text.lstrip()
    return stripped.startswith('{') or stripped.startswith('[')


def _truncate_text(text: str, max_bytes: int) -> tuple[str, bool]:
    encoded = text.encode('utf-8')
    if len(encoded) <= max_bytes:
        return text, False
    truncated = encoded[:max_bytes].decode('utf-8', errors='ignore')
    return truncated, True


def parse_response(
    response: ResponseData,
    max_preview_bytes: int = MAX_PREVIEW_BYTES,
) -> ParsedResponse:
    """Parse a ResponseData into a UI-safe ParsedResponse."""
    size_display = format_size(response.size_bytes)
    duration_display = format_duration(response.elapsed_ms)

    if is_binary_response(response.content_type, response.body_bytes):
        ctype = response.content_type or 'unknown type'
        notice = (
            f'Binary response ({ctype}, {size_display}) cannot be displayed as text. '
            'Use Save to download it.'
        )
        return ParsedResponse(
            status_code=response.status_code,
            reason_phrase=response.reason_phrase,
            headers=response.headers,
            formatted_body='',
            raw_body='',
            is_json=False,
            is_binary=True,
            is_truncated=False,
            size_display=size_display,
            duration_display=duration_display,
            notice=notice,
        )

    raw_text = response.body_text
    is_truncated = False
    is_json = False
    notice = ''

    # Avoid parsing or inserting very large bodies into a single text widget.
    if response.size_bytes > max_preview_bytes:
        raw_preview, is_truncated = _truncate_text(raw_text, max_preview_bytes)
        formatted_preview = raw_preview
        notice = (
            f'Response is large ({size_display}). Showing the first '
            f'{format_size(max_preview_bytes)}. Use Save or Copy for the full body.'
        )
    else:
        raw_preview = raw_text
        formatted_preview = raw_text
        if raw_text.strip() and _looks_like_json(response.content_type, raw_text):
            try:
                parsed = json.loads(raw_text)
                formatted_preview = json.dumps(parsed, indent=2, ensure_ascii=False)
                is_json = True
            except json.JSONDecodeError as exc:
                notice = f'Invalid JSON (line {exc.lineno}, column {exc.colno}): {exc.msg}. Showing raw text.'

    return ParsedResponse(
        status_code=response.status_code,
        reason_phrase=response.reason_phrase,
        headers=response.headers,
        formatted_body=formatted_preview,
        raw_body=raw_preview,
        is_json=is_json,
        is_binary=False,
        is_truncated=is_truncated,
        size_display=size_display,
        duration_display=duration_display,
        notice=notice,
    )


def parse_set_cookies(headers: list[tuple[str, str]]) -> list[tuple[str, str, str]]:
    """Parse Set-Cookie headers into (name, value, attributes) tuples."""
    cookies: list[tuple[str, str, str]] = []
    for key, value in headers:
        if key.lower() != 'set-cookie':
            continue
        parts = [p.strip() for p in value.split(';')]
        if not parts or '=' not in parts[0]:
            continue
        name, cookie_val = parts[0].split('=', 1)
        attrs = '; '.join(parts[1:]) if len(parts) > 1 else ''
        cookies.append((name.strip(), cookie_val.strip(), attrs))
    return cookies
