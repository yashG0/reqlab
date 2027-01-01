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

"""UI-independent HTTP response parsing, language detection, formatting, and safety guards."""

import csv
from dataclasses import dataclass
from html.parser import HTMLParser
import io
import json
from urllib.parse import parse_qsl
import xml.dom.minidom

from .http_client import ResponseData

MAX_PREVIEW_BYTES = 512 * 1024       # 512 KB preview cap (D2)
MAX_FORMAT_BYTES = 256 * 1024        # 256 KB pretty-print cap to stay snappy
MAX_TREE_JSON_BYTES = 5 * 1024 * 1024  # 5 MB lazy JSON tree cap
MAX_LONG_LINE_CHARS = 4096           # Auto-disable wrap above this line length
MAX_HIGHLIGHT_BYTES = 384 * 1024     # Disable syntax highlighting above this size
MAX_HIGHLIGHT_LINE_CHARS = 65536     # Disable syntax highlighting above this max line len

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

# Content types that match a binary prefix above but are actually readable text.
TEXT_LIKE_CONTENT_TYPES = (
    'image/svg+xml',
)

IMAGE_MIME_INFO = {
    'image/png': ('PNG', 'png'),
    'image/jpeg': ('JPEG', 'jpg'),
    'image/jpg': ('JPEG', 'jpg'),
    'image/webp': ('WEBP', 'webp'),
    'image/gif': ('GIF', 'gif'),
    'image/bmp': ('BMP', 'bmp'),
    'image/x-icon': ('ICO', 'ico'),
    'image/vnd.microsoft.icon': ('ICO', 'ico'),
    'image/avif': ('AVIF', 'avif'),
    'image/svg+xml': ('SVG', 'svg'),
}

MAX_INLINE_STYLE_FORMAT_BYTES = 8 * 1024

HTML_VOID_ELEMENTS = frozenset({
    'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
    'link', 'meta', 'param', 'source', 'track', 'wbr',
})

HTML_RAW_ELEMENTS = frozenset({'pre', 'textarea', 'script', 'style'})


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
    language_id: str | None = None
    format_label: str = 'TEXT'
    file_ext: str = 'txt'
    is_formatted: bool = False
    has_long_lines: bool = False
    max_line_length: int = 0
    is_image: bool = False
    line_count: int = 0
    minified_warning: str = ''
    has_json_tree: bool = False
    json_data: object = None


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
    if lowered in TEXT_LIKE_CONTENT_TYPES:
        return False
    if any(lowered.startswith(prefix) for prefix in BINARY_CONTENT_PREFIXES):
        return True
    sample = body_bytes[:4096]
    return b'\x00' in sample


def is_image_response(content_type: str) -> bool:
    """Return True if the Content-Type describes a previewable image (including SVG)."""
    lowered = content_type.lower().split(';', 1)[0].strip()
    return lowered in IMAGE_MIME_INFO or lowered.startswith('image/')


def measure_max_line_length(text: str) -> int:
    """Return the character length of the longest line in text (C-speed split)."""
    if not text:
        return 0
    return max((len(line) for line in text.split('\n')), default=0)


def parse_csv_preview(
    text: str,
    delimiter: str = ',',
    max_rows: int = 500,
    max_cols: int = 32,
) -> tuple[list[str], list[list[str]], bool]:
    """Parse CSV/TSV into (headers, rows, truncated) safely using stdlib csv."""
    if not text.strip():
        return [], [], False
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    try:
        raw_headers = next(reader, [])
    except csv.Error:
        return [], [], False
    if not raw_headers:
        return [], [], False

    col_count = min(len(raw_headers), max_cols)
    truncated = len(raw_headers) > max_cols
    headers = [h.strip() or f'Col {i + 1}' for i, h in enumerate(raw_headers[:col_count])]
    rows: list[list[str]] = []
    try:
        for raw_row in reader:
            if not any(cell.strip() for cell in raw_row):
                continue
            if len(rows) >= max_rows:
                truncated = True
                break
            if len(raw_row) > col_count:
                truncated = True
            padded = list(raw_row[:col_count])
            if len(padded) < col_count:
                padded.extend([''] * (col_count - len(padded)))
            rows.append(padded)
    except csv.Error:
        pass
    return headers, rows, truncated


def detect_language(content_type: str, text: str) -> tuple[str | None, str, str]:
    """Detect (gtksource_lang_id, badge_label, file_extension) from Content-Type or content."""
    mime = content_type.lower().split(';', 1)[0].strip()

    # Content-Type matching
    if mime:
        if 'jsonl' in mime or 'jsonlines' in mime:
            return ('json', 'JSON Lines', 'jsonl')
        if 'ndjson' in mime or 'json-seq' in mime:
            return ('json', 'JSON Lines', 'ndjson')
        if 'json' in mime:
            return ('json', 'JSON', 'json')
        if mime == 'image/svg+xml':
            return ('xml', 'SVG', 'svg')
        if mime in ('text/html', 'application/xhtml+xml') or 'html' in mime:
            return ('html', 'HTML', 'html')
        if 'rss+xml' in mime:
            return ('xml', 'RSS', 'xml')
        if 'atom+xml' in mime:
            return ('xml', 'ATOM', 'xml')
        if 'xml' in mime:
            return ('xml', 'XML', 'xml')
        if 'css' in mime:
            return ('css', 'CSS', 'css')
        if 'typescript' in mime:
            return ('typescript', 'TS', 'ts')
        if 'javascript' in mime or 'ecmascript' in mime:
            return ('js', 'JS', 'js')
        if 'yaml' in mime or 'x-yaml' in mime:
            return ('yaml', 'YAML', 'yaml')
        if 'markdown' in mime:
            return ('markdown', 'MD', 'md')
        if mime == 'text/csv':
            return ('csv', 'CSV', 'csv')
        if mime == 'text/tab-separated-values':
            return ('csv', 'TSV', 'tsv')
        if 'sql' in mime:
            return ('sql', 'SQL', 'sql')
        if mime == 'application/x-www-form-urlencoded':
            return ('ini', 'FORM', 'txt')
        if 'toml' in mime:
            return ('toml', 'TOML', 'toml')
        if 'shellscript' in mime or mime.endswith('/x-sh'):
            return ('sh', 'SH', 'sh')
        if mime == 'text/event-stream':
            return (None, 'SSE', 'txt')
        if mime == 'text/plain':
            # Fall through to light content sniffing only for structured payloads
            pass

    # Light content sniffing when Content-Type is missing or generic text/plain
    stripped = text.lstrip()[:512]
    lowered = stripped.lower()
    if stripped.startswith('{') or stripped.startswith('['):
        return ('json', 'JSON', 'json')
    if lowered.startswith('<!doctype html') or lowered.startswith('<html'):
        return ('html', 'HTML', 'html')
    if lowered.startswith('<svg'):
        return ('xml', 'SVG', 'svg')
    if lowered.startswith('<?xml'):
        return ('xml', 'XML', 'xml')
    if lowered.startswith('<head') or lowered.startswith('<body') or lowered.startswith('<div'):
        return ('html', 'HTML', 'html')

    return (None, 'TEXT', 'txt')


def _truncate_text(text: str, max_bytes: int) -> tuple[str, bool]:
    encoded = text.encode('utf-8')
    if len(encoded) <= max_bytes:
        return text, False
    truncated = encoded[:max_bytes].decode('utf-8', errors='ignore')
    return truncated, True


class _PrettyHTMLFormatter(HTMLParser):
    """Lightweight stdlib HTML/tag indenter using typed tokens for safe raw blocks."""

    def __init__(self, indent_str: str = '  '):
        super().__init__(convert_charrefs=False)
        self._indent_str = indent_str
        self._depth = 0
        self._raw_tag: str | None = None
        self._raw_buf: list[str] = []
        self._text_buf: list[str] = []
        self._lines: list[str] = []

    def _pad(self) -> str:
        return self._indent_str * self._depth

    def _flush_text(self):
        if not self._text_buf:
            return
        combined = ''.join(self._text_buf).strip()
        self._text_buf.clear()
        if combined:
            self._lines.append(f'{self._pad()}{combined}')

    def _flush_raw_block(self):
        if not self._raw_buf:
            return
        content = ''.join(self._raw_buf).strip('\n')
        self._raw_buf.clear()
        if not content.strip():
            return
        if self._raw_tag == 'style' and len(content) <= MAX_INLINE_STYLE_FORMAT_BYTES:
            formatted_css, changed = _format_css(content)
            if changed:
                pad = self._indent_str * (self._depth + 1)
                for line in formatted_css.splitlines():
                    self._lines.append(f'{pad}{line}' if line.strip() else '')
                return
        self._lines.append(content)

    def handle_decl(self, decl: str):
        self._flush_text()
        self._lines.append(f'{self._pad()}<!{decl}>')

    def handle_pi(self, data: str):
        self._flush_text()
        self._lines.append(f'{self._pad()}<?{data}>')

    def handle_comment(self, data: str):
        if self._raw_tag is not None:
            self._raw_buf.append(f'<!--{data}-->')
            return
        self._flush_text()
        self._lines.append(f'{self._pad()}<!--{data}-->')

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]):
        raw_tag = self.get_starttag_text() or f'<{tag}>'
        tag_lower = tag.lower()
        if self._raw_tag is not None:
            self._raw_buf.append(raw_tag)
            return

        self._flush_text()
        self._lines.append(f'{self._pad()}{raw_tag}')
        if tag_lower in HTML_RAW_ELEMENTS:
            self._raw_tag = tag_lower
            self._raw_buf.clear()
        elif tag_lower not in HTML_VOID_ELEMENTS:
            self._depth += 1

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]):
        raw_tag = self.get_starttag_text() or f'<{tag} />'
        if self._raw_tag is not None:
            self._raw_buf.append(raw_tag)
            return
        self._flush_text()
        self._lines.append(f'{self._pad()}{raw_tag}')

    def handle_endtag(self, tag: str):
        tag_lower = tag.lower()
        if self._raw_tag is not None:
            if tag_lower == self._raw_tag:
                self._flush_raw_block()
                self._raw_tag = None
                self._lines.append(f'{self._pad()}</{tag}>')
            else:
                self._raw_buf.append(f'</{tag}>')
            return

        if tag_lower in HTML_VOID_ELEMENTS:
            return
        self._flush_text()
        if self._depth > 0:
            self._depth -= 1
        self._lines.append(f'{self._pad()}</{tag}>')

    def handle_data(self, data: str):
        if self._raw_tag is not None:
            self._raw_buf.append(data)
            return
        self._text_buf.append(data)

    def handle_entityref(self, name: str):
        token = f'&{name};'
        if self._raw_tag is not None:
            self._raw_buf.append(token)
        else:
            self._text_buf.append(token)

    def handle_charref(self, name: str):
        token = f'&#{name};'
        if self._raw_tag is not None:
            self._raw_buf.append(token)
        else:
            self._text_buf.append(token)

    def get_result(self) -> str:
        self._flush_text()
        if self._raw_tag is not None:
            self._flush_raw_block()
            self._raw_tag = None

        lines = self._lines
        # Collapse short single-line leaf elements: <title>\n  Google\n</title> -> <title>Google</title>
        collapsed: list[str] = []
        i = 0
        n = len(lines)
        while i < n:
            if i + 2 < n:
                open_line = lines[i]
                text_line = lines[i + 1]
                close_line = lines[i + 2]
                open_s = open_line.strip()
                text_s = text_line.strip()
                close_s = close_line.strip()
                if (
                    open_s.startswith('<')
                    and open_s.endswith('>')
                    and not open_s.startswith(('</', '<!', '<?'))
                    and not open_s.endswith('/>')
                    and close_s.startswith('</')
                    and close_s.endswith('>')
                    and text_s
                    and not text_s.startswith('<')
                    and '\n' not in text_s
                    and len(open_s) + len(text_s) + len(close_s) <= 120
                ):
                    tag_name = open_s[1:].split(None, 1)[0].rstrip('>').lower()
                    close_tag = close_s[2:-1].strip().lower()
                    if tag_name == close_tag and tag_name not in HTML_RAW_ELEMENTS:
                        indent = open_line[: len(open_line) - len(open_line.lstrip())]
                        collapsed.append(f'{indent}{open_s}{text_s}{close_s}')
                        i += 3
                        continue
            collapsed.append(lines[i])
            i += 1
        return '\n'.join(collapsed)


def _format_html(text: str) -> tuple[str, bool]:
    """Pretty-print HTML cleanly using stdlib HTMLParser."""
    try:
        formatter = _PrettyHTMLFormatter()
        formatter.feed(text)
        formatter.close()
        result = formatter.get_result()
        if result and result != text:
            return result, True
        return text, False
    except Exception:
        return text, False


def _format_xml(text: str) -> tuple[str, bool]:
    """Pretty-print XML/SVG using minidom, falling back to the tag formatter."""
    try:
        dom = xml.dom.minidom.parseString(text.encode('utf-8'))
        pretty = dom.toprettyxml(indent='  ')
        lines = [line for line in pretty.splitlines() if line.strip()]
        # Preserve original lack of XML declaration if input didn't have one
        if not text.lstrip().startswith('<?xml') and lines and lines[0].startswith('<?xml'):
            lines = lines[1:]
        result = '\n'.join(lines)
        return result, result != text
    except Exception:
        return _format_html(text)


def _format_css(text: str) -> tuple[str, bool]:
    """Format minified CSS with clean 2-space brace indentation."""
    out: list[str] = []
    indent = 0
    in_string: str | None = None
    in_comment = False
    escape = False
    i = 0
    n = len(text)

    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ''

        if in_comment:
            out.append(ch)
            if ch == '*' and nxt == '/':
                out.append('/')
                in_comment = False
                i += 2
                continue
            i += 1
            continue

        if in_string is not None:
            out.append(ch)
            if escape:
                escape = False
            elif ch == '\\':
                escape = True
            elif ch == in_string:
                in_string = None
            i += 1
            continue

        if ch == '/' and nxt == '*':
            out.append('/*')
            in_comment = True
            i += 2
            continue
        if ch in ('"', "'"):
            in_string = ch
            out.append(ch)
            i += 1
            continue
        if ch == '{':
            # Trim trailing horizontal spaces before brace
            while out and out[-1] in (' ', '\t'):
                out.pop()
            out.append(' {\n')
            indent += 1
            out.append('  ' * indent)
            i += 1
            while i < n and text[i] in (' ', '\t', '\r', '\n'):
                i += 1
            continue
        if ch == '}':
            if indent > 0:
                indent -= 1
            while out and out[-1] in (' ', '\t'):
                out.pop()
            if out and not out[-1].endswith('\n'):
                out.append('\n')
            out.append('  ' * indent + '}\n')
            i += 1
            while i < n and text[i] in (' ', '\t', '\r', '\n'):
                i += 1
            if i < n and text[i] != '}':
                out.append('  ' * indent)
            continue
        if ch == ';':
            out.append(';\n')
            i += 1
            while i < n and text[i] in (' ', '\t', '\r', '\n'):
                i += 1
            if i < n and text[i] != '}':
                out.append('  ' * indent)
            continue
        if ch in ('\r', '\n'):
            i += 1
            continue
        out.append(ch)
        i += 1

    result = ''.join(out).strip()
    return (result, result != text) if result else (text, False)


def _format_form_urlencoded(text: str) -> tuple[str, bool]:
    """Decode application/x-www-form-urlencoded body into readable key = value lines."""
    pairs = parse_qsl(text.strip(), keep_blank_values=True)
    if not pairs:
        return text, False
    result = '\n'.join(f'{k} = {v}' for k, v in pairs)
    return result, result != text


def _format_ndjson(text: str) -> tuple[str, bool, str, list[object] | None]:
    """Format newline-delimited JSON / JSON Lines line by line, reporting invalid line numbers."""
    lines_out: list[str] = []
    parsed_items: list[object] = []
    invalid_lines: list[int] = []
    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
            lines_out.append(json.dumps(obj, indent=2, ensure_ascii=False))
            parsed_items.append(obj)
        except json.JSONDecodeError:
            lines_out.append(raw_line)
            invalid_lines.append(lineno)

    err_note = ''
    if invalid_lines:
        if len(invalid_lines) == 1:
            err_note = f'Invalid JSON on line {invalid_lines[0]}. Showing raw text for that line.'
        else:
            shown = ', '.join(str(n) for n in invalid_lines[:5])
            extra = f' (+{len(invalid_lines) - 5} more)' if len(invalid_lines) > 5 else ''
            err_note = f'Invalid JSON on lines {shown}{extra}. Showing raw text for invalid lines.'

    if parsed_items:
        return '\n'.join(lines_out), True, err_note, parsed_items
    return text, False, err_note or 'Could not parse JSON Lines. Showing raw text.', None


def parse_response(
    response: ResponseData,
    max_preview_bytes: int = MAX_PREVIEW_BYTES,
    max_format_bytes: int = MAX_FORMAT_BYTES,
) -> ParsedResponse:
    """Parse a ResponseData into a language-aware, UI-safe ParsedResponse."""
    size_display = format_size(response.size_bytes)
    duration_display = format_duration(response.elapsed_ms)

    if is_binary_response(response.content_type, response.body_bytes):
        mime = response.content_type.lower().split(';', 1)[0].strip()
        is_img = is_image_response(response.content_type)
        img_label, img_ext = IMAGE_MIME_INFO.get(mime, ('IMAGE', 'img') if is_img else ('BINARY', 'bin'))
        ctype = response.content_type or 'unknown type'
        notice = (
            ''
            if is_img
            else (
                f'Binary response ({ctype}, {size_display}) cannot be displayed as text. '
                'Use Save to download it.'
            )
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
            language_id=None,
            format_label=img_label,
            file_ext=img_ext,
            is_image=is_img,
        )

    raw_text = response.body_text
    lang_id, format_label, file_ext = detect_language(response.content_type, raw_text)
    is_truncated = False
    is_json = False
    is_formatted = False
    has_json_tree = False
    json_data = None
    notices: list[str] = []

    if response.size_bytes > max_preview_bytes:
        raw_preview, is_truncated = _truncate_text(raw_text, max_preview_bytes)
        formatted_preview = raw_preview
        notices.append(
            f'Response is large ({size_display}). Showing the first '
            f'{format_size(max_preview_bytes)}. Use Save or Copy for the full body.'
        )
        # Still parse JSON / JSON Lines up to MAX_TREE_JSON_BYTES for the lazy virtualized Tree view
        if lang_id == 'json' and response.size_bytes <= MAX_TREE_JSON_BYTES:
            if format_label == 'JSON Lines':
                _fmt, ok, err_note, items = _format_ndjson(raw_text)
                if ok and items:
                    json_data = items
                    has_json_tree = True
                    is_json = True
                if err_note:
                    notices.append(err_note)
            else:
                try:
                    json_data = json.loads(raw_text)
                    if isinstance(json_data, (dict, list)):
                        has_json_tree = True
                        is_json = True
                except json.JSONDecodeError:
                    json_data = None
    else:
        raw_preview = raw_text
        formatted_preview = raw_text
        can_format = bool(raw_text.strip()) and response.size_bytes <= max_format_bytes

        if can_format:
            if format_label == 'JSON Lines':
                formatted_preview, is_formatted, err_note, items = _format_ndjson(raw_text)
                is_json = is_formatted
                if items:
                    json_data = items
                    has_json_tree = True
                if err_note:
                    notices.append(err_note)
            elif lang_id == 'json':
                try:
                    parsed = json.loads(raw_text)
                    formatted_preview = json.dumps(parsed, indent=2, ensure_ascii=False)
                    is_json = True
                    is_formatted = True
                    if isinstance(parsed, (dict, list)):
                        json_data = parsed
                        has_json_tree = True
                except json.JSONDecodeError as exc:
                    notices.append(
                        f'Invalid JSON (line {exc.lineno}, column {exc.colno}): {exc.msg}. Showing raw text.'
                    )
            elif lang_id == 'html':
                formatted_preview, is_formatted = _format_html(raw_text)
            elif lang_id == 'xml':
                formatted_preview, is_formatted = _format_xml(raw_text)
            elif lang_id == 'css':
                formatted_preview, is_formatted = _format_css(raw_text)
            elif format_label == 'FORM':
                formatted_preview, is_formatted = _format_form_urlencoded(raw_text)
        elif response.size_bytes > max_format_bytes:
            notices.append(
                f'Large {format_label} response ({size_display}); auto-formatting skipped for speed.'
            )
            if lang_id == 'json' and response.size_bytes <= MAX_TREE_JSON_BYTES:
                if format_label == 'JSON Lines':
                    _fmt, ok, err_note, items = _format_ndjson(raw_text)
                    if ok and items:
                        json_data = items
                        has_json_tree = True
                        is_json = True
                    if err_note:
                        notices.append(err_note)
                else:
                    try:
                        parsed = json.loads(raw_text)
                        if isinstance(parsed, (dict, list)):
                            json_data = parsed
                            has_json_tree = True
                            is_json = True
                    except json.JSONDecodeError:
                        pass

    max_line_len = measure_max_line_length(formatted_preview)
    has_long_lines = max_line_len > MAX_LONG_LINE_CHARS
    line_count = formatted_preview.count('\n') + 1 if formatted_preview else 0
    is_img = is_image_response(response.content_type)
    minified_warning = (
        f'Long minified lines ({format_size(max_line_len)} max). Line wrap is disabled for smooth scrolling.'
        if has_long_lines and not is_truncated
        else ''
    )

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
        notice=' '.join(notices),
        language_id=lang_id,
        format_label=format_label,
        file_ext=file_ext,
        is_formatted=is_formatted,
        has_long_lines=has_long_lines,
        max_line_length=max_line_len,
        is_image=is_img,
        line_count=line_count,
        minified_warning=minified_warning,
        has_json_tree=has_json_tree,
        json_data=json_data,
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
