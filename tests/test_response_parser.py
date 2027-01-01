"""Unit tests for core.response_parser."""

import unittest

from src.core.http_client import ResponseData
from src.core.response_parser import (
    MAX_LONG_LINE_CHARS,
    detect_language,
    format_duration,
    format_size,
    is_binary_response,
    is_image_response,
    measure_max_line_length,
    parse_csv_preview,
    parse_response,
)


def _make_response(body: bytes, content_type: str = 'text/plain', status: int = 200, elapsed_ms: float = 142.0):
    return ResponseData(
        status_code=status,
        reason_phrase='OK' if status == 200 else 'Error',
        headers=[('Content-Type', content_type)],
        body_bytes=body,
        body_text=body.decode('utf-8', errors='replace'),
        content_type=content_type,
        elapsed_ms=elapsed_ms,
        size_bytes=len(body),
        url='https://api.example.com/test',
        http_version='HTTP/1.1',
    )


class TestResponseParser(unittest.TestCase):
    def test_format_size(self):
        self.assertEqual(format_size(0), '0 B')
        self.assertEqual(format_size(512), '512 B')
        self.assertEqual(format_size(2048), '2.0 KB')
        self.assertEqual(format_size(2 * 1024 * 1024), '2.00 MB')

    def test_format_duration(self):
        self.assertEqual(format_duration(45.2), '45 ms')
        self.assertEqual(format_duration(1250.0), '1.25 s')

    def test_pretty_prints_valid_json(self):
        res = _make_response(b'{"a":1,"b":[2,3]}', 'application/json; charset=utf-8')
        parsed = parse_response(res)
        self.assertTrue(parsed.is_json)
        self.assertTrue(parsed.is_formatted)
        self.assertEqual(parsed.language_id, 'json')
        self.assertEqual(parsed.format_label, 'JSON')
        self.assertEqual(parsed.file_ext, 'json')
        self.assertFalse(parsed.is_binary)
        self.assertFalse(parsed.is_truncated)
        self.assertEqual(parsed.formatted_body, '{\n  "a": 1,\n  "b": [\n    2,\n    3\n  ]\n}')
        self.assertEqual(parsed.raw_body, '{"a":1,"b":[2,3]}')
        self.assertEqual(parsed.notice, '')

    def test_invalid_json_handled_gracefully(self):
        res = _make_response(b'{not valid json', 'application/json')
        parsed = parse_response(res)
        self.assertFalse(parsed.is_json)
        self.assertFalse(parsed.is_formatted)
        self.assertEqual(parsed.formatted_body, '{not valid json')
        self.assertIn('Invalid JSON', parsed.notice)

    def test_formats_minified_html_cleanly(self):
        html = b'<!doctype html><html><head><meta charset="utf-8"><title>Test</title></head><body><div><p>Hello &amp; welcome</p><br><img src="a.png"></div><script>var x=1;</script></body></html>'
        res = _make_response(html, 'text/html; charset=UTF-8')
        parsed = parse_response(res)
        self.assertEqual(parsed.language_id, 'html')
        self.assertEqual(parsed.format_label, 'HTML')
        self.assertEqual(parsed.file_ext, 'html')
        self.assertTrue(parsed.is_formatted)
        self.assertIn('<!doctype html>\n<html>\n  <head>', parsed.formatted_body)
        self.assertIn('    <meta charset="utf-8">\n    <title>Test</title>', parsed.formatted_body)
        self.assertIn('      <p>Hello &amp; welcome</p>', parsed.formatted_body)
        self.assertIn('var x=1;', parsed.formatted_body)
        self.assertEqual(parsed.raw_body, html.decode('utf-8'))

    def test_formats_xml_and_svg_as_text(self):
        svg = b'<svg xmlns="http://www.w3.org/2000/svg"><circle cx="10" cy="10" r="5"/></svg>'
        self.assertFalse(is_binary_response('image/svg+xml', svg))
        parsed_svg = parse_response(_make_response(svg, 'image/svg+xml'))
        self.assertFalse(parsed_svg.is_binary)
        self.assertEqual(parsed_svg.language_id, 'xml')
        self.assertEqual(parsed_svg.format_label, 'SVG')
        self.assertEqual(parsed_svg.file_ext, 'svg')
        self.assertTrue(parsed_svg.is_formatted)
        self.assertIn('\n  <circle', parsed_svg.formatted_body)

        xml = b'<?xml version="1.0"?><root><item id="1">ok</item></root>'
        parsed_xml = parse_response(_make_response(xml, 'application/xml'))
        self.assertEqual(parsed_xml.format_label, 'XML')
        self.assertEqual(parsed_xml.file_ext, 'xml')
        self.assertTrue(parsed_xml.is_formatted)
        self.assertIn('\n  <item', parsed_xml.formatted_body)

    def test_formats_css_and_form_urlencoded_and_ndjson(self):
        css = b'body{margin:0;color:#fff;}a:hover{text-decoration:underline;}'
        parsed_css = parse_response(_make_response(css, 'text/css'))
        self.assertEqual(parsed_css.language_id, 'css')
        self.assertEqual(parsed_css.format_label, 'CSS')
        self.assertTrue(parsed_css.is_formatted)
        self.assertIn('body {\n  margin:0;\n  color:#fff;\n}', parsed_css.formatted_body)

        form = b'name=Yash+G&role=dev&empty='
        parsed_form = parse_response(_make_response(form, 'application/x-www-form-urlencoded'))
        self.assertEqual(parsed_form.format_label, 'FORM')
        self.assertTrue(parsed_form.is_formatted)
        self.assertEqual(parsed_form.formatted_body, 'name = Yash G\nrole = dev\nempty = ')

        ndjson = b'{"id":1}\n{"id":2}\n'
        parsed_nd = parse_response(_make_response(ndjson, 'application/x-ndjson'))
        self.assertEqual(parsed_nd.format_label, 'JSON Lines')
        self.assertEqual(parsed_nd.file_ext, 'ndjson')
        self.assertTrue(parsed_nd.is_json)
        self.assertTrue(parsed_nd.is_formatted)
        self.assertTrue(parsed_nd.has_json_tree)
        self.assertEqual(parsed_nd.json_data, [{'id': 1}, {'id': 2}])

    def test_jsonl_valid_and_invalid_line_reporting(self):
        jsonl = b'{"id":1,"ok":true}\n{broken line}\n{"id":3}\n'
        parsed = parse_response(_make_response(jsonl, 'application/jsonl; charset=utf-8'))
        self.assertEqual(parsed.language_id, 'json')
        self.assertEqual(parsed.format_label, 'JSON Lines')
        self.assertEqual(parsed.file_ext, 'jsonl')
        self.assertTrue(parsed.is_json)
        self.assertTrue(parsed.is_formatted)
        self.assertTrue(parsed.has_json_tree)
        self.assertEqual(parsed.json_data, [{'id': 1, 'ok': True}, {'id': 3}])
        self.assertIn('{\n  "id": 1,\n  "ok": true\n}', parsed.formatted_body)
        self.assertIn('{broken line}', parsed.formatted_body)
        self.assertIn('line 2', parsed.notice.lower())

        all_bad = b'not-json-1\nnot-json-2\n'
        parsed_bad = parse_response(_make_response(all_bad, 'application/jsonl'))
        self.assertEqual(parsed_bad.format_label, 'JSON Lines')
        self.assertFalse(parsed_bad.is_formatted)
        self.assertFalse(parsed_bad.has_json_tree)
        self.assertEqual(parsed_bad.formatted_body, all_bad.decode('utf-8'))
        self.assertIn('1, 2', parsed_bad.notice)

    def test_detect_language_rest_formats(self):
        self.assertEqual(detect_language('application/javascript', ''), ('js', 'JS', 'js'))
        self.assertEqual(detect_language('application/typescript', ''), ('typescript', 'TS', 'ts'))
        self.assertEqual(detect_language('application/x-yaml', ''), ('yaml', 'YAML', 'yaml'))
        self.assertEqual(detect_language('text/markdown', ''), ('markdown', 'MD', 'md'))
        self.assertEqual(detect_language('text/csv', ''), ('csv', 'CSV', 'csv'))
        self.assertEqual(detect_language('application/sql', ''), ('sql', 'SQL', 'sql'))
        self.assertEqual(detect_language('text/plain', '<!DOCTYPE html><html></html>'), ('html', 'HTML', 'html'))
        self.assertEqual(detect_language('', '{"ok": true}'), ('json', 'JSON', 'json'))

    def test_long_minified_line_detected(self):
        long_script = 'a' * (MAX_LONG_LINE_CHARS + 500)
        html = f'<html><body><script>{long_script}</script></body></html>'.encode('utf-8')
        parsed = parse_response(_make_response(html, 'text/html'))
        self.assertTrue(parsed.has_long_lines)
        self.assertGreater(parsed.max_line_length, MAX_LONG_LINE_CHARS)
        self.assertIn('minified lines', parsed.minified_warning.lower())
        self.assertEqual(parsed.notice, '')
        self.assertGreater(parsed.line_count, 3)
        self.assertEqual(measure_max_line_length('ab\ncdef\ng'), 4)

    def test_inline_style_and_adjacent_scripts_formatted(self):
        html = b'<html><head><style>body{margin:0;color:#fff}</style><script>var a=1;</script><script>var b=2;</script></head></html>'
        parsed = parse_response(_make_response(html, 'text/html'))
        self.assertIn('body {\n', parsed.formatted_body)
        self.assertIn('</script>\n    <script>', parsed.formatted_body)

    def test_image_detection_and_csv_preview(self):
        self.assertTrue(is_image_response('image/png'))
        self.assertTrue(is_image_response('image/svg+xml'))
        self.assertFalse(is_image_response('application/json'))

        png = _make_response(b'\x89PNG\r\n\x1a\n', 'image/png')
        parsed_png = parse_response(png)
        self.assertTrue(parsed_png.is_binary)
        self.assertTrue(parsed_png.is_image)
        self.assertEqual(parsed_png.format_label, 'PNG')
        self.assertEqual(parsed_png.file_ext, 'png')
        self.assertEqual(parsed_png.notice, '')

        csv_text = 'id,name,role\n1,"Gaurkar, Yash",dev\n2,Sam,ops\n'
        headers, rows, truncated = parse_csv_preview(csv_text)
        self.assertEqual(headers, ['id', 'name', 'role'])
        self.assertEqual(rows, [['1', 'Gaurkar, Yash', 'dev'], ['2', 'Sam', 'ops']])
        self.assertFalse(truncated)

        h2, r2, trunc2 = parse_csv_preview('a,b\n' + '1,2\n' * 10, max_rows=3)
        self.assertEqual(h2, ['a', 'b'])
        self.assertEqual(len(r2), 3)
        self.assertTrue(trunc2)

    def test_binary_response_detected(self):
        self.assertTrue(is_binary_response('image/png', b'\x89PNG\r\n'))
        self.assertTrue(is_binary_response('text/plain', b'abc\x00def'))
        res = _make_response(b'\x00\x01\x02\x03', 'application/octet-stream')
        parsed = parse_response(res)
        self.assertTrue(parsed.is_binary)
        self.assertFalse(parsed.is_image)
        self.assertEqual(parsed.formatted_body, '')
        self.assertEqual(parsed.format_label, 'BINARY')
        self.assertIn('Binary response', parsed.notice)

    def test_large_response_is_truncated(self):
        big = b'x' * 1024
        res = _make_response(big, 'text/plain')
        parsed = parse_response(res, max_preview_bytes=128)
        self.assertTrue(parsed.is_truncated)
        self.assertEqual(len(parsed.raw_body.encode('utf-8')), 128)
        self.assertIn('large', parsed.notice.lower())

    def test_large_json_still_exposes_tree_data(self):
        import json
        payload = json.dumps({'items': [{'id': i, 'name': f'item-{i}'} for i in range(40)]}).encode('utf-8')
        res = _make_response(payload, 'application/json')
        parsed = parse_response(res, max_preview_bytes=128)
        self.assertTrue(parsed.is_truncated)
        self.assertTrue(parsed.is_json)
        self.assertTrue(parsed.has_json_tree)
        self.assertEqual(len(parsed.json_data['items']), 40)


if __name__ == '__main__':
    unittest.main()
