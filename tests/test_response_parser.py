"""Unit tests for core.response_parser."""

import unittest

from src.core.http_client import ResponseData
from src.core.response_parser import (
    format_duration,
    format_size,
    is_binary_response,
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
        self.assertFalse(parsed.is_binary)
        self.assertFalse(parsed.is_truncated)
        self.assertEqual(parsed.formatted_body, '{\n  "a": 1,\n  "b": [\n    2,\n    3\n  ]\n}')
        self.assertEqual(parsed.raw_body, '{"a":1,"b":[2,3]}')
        self.assertEqual(parsed.notice, '')

    def test_invalid_json_handled_gracefully(self):
        res = _make_response(b'{not valid json', 'application/json')
        parsed = parse_response(res)
        self.assertFalse(parsed.is_json)
        self.assertEqual(parsed.formatted_body, '{not valid json')
        self.assertIn('Invalid JSON', parsed.notice)

    def test_binary_response_detected(self):
        self.assertTrue(is_binary_response('image/png', b'\x89PNG\r\n'))
        self.assertTrue(is_binary_response('text/plain', b'abc\x00def'))
        res = _make_response(b'\x89PNG\r\n\x1a\n', 'image/png')
        parsed = parse_response(res)
        self.assertTrue(parsed.is_binary)
        self.assertEqual(parsed.formatted_body, '')
        self.assertIn('Binary response', parsed.notice)

    def test_large_response_is_truncated(self):
        big = b'x' * 1024
        res = _make_response(big, 'text/plain')
        parsed = parse_response(res, max_preview_bytes=128)
        self.assertTrue(parsed.is_truncated)
        self.assertEqual(len(parsed.raw_body.encode('utf-8')), 128)
        self.assertIn('large', parsed.notice.lower())


if __name__ == '__main__':
    unittest.main()
