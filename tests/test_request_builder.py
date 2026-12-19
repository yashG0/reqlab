"""Unit tests for core.request_builder."""

import json
import unittest

from src.core.request_builder import (
    HTTP_METHODS,
    KeyValueEntry,
    RequestConfig,
    build_headers_dict,
    build_url_with_params,
    format_json_body,
    validate_request,
)


class TestRequestBuilder(unittest.TestCase):
    def test_supported_methods(self):
        self.assertEqual(
            HTTP_METHODS,
            ('GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS'),
        )

    def test_build_url_with_params_merges_enabled_only(self):
        params = [
            KeyValueEntry(key='page', value='2', enabled=True),
            KeyValueEntry(key='skip', value='1', enabled=False),
            KeyValueEntry(key=' ', value='ignored', enabled=True),
        ]
        result = build_url_with_params('https://api.example.com/items?limit=10', params)
        self.assertEqual(result, 'https://api.example.com/items?limit=10&page=2')

    def test_build_url_with_params_empty_url(self):
        self.assertEqual(
            build_url_with_params('   ', [KeyValueEntry('a', '1')]),
            '',
        )

    def test_build_headers_dict_filters_disabled_and_blank(self):
        headers = [
            KeyValueEntry('Authorization', 'Bearer token', True),
            KeyValueEntry('X-Disabled', 'no', False),
            KeyValueEntry('  ', 'value', True),
        ]
        self.assertEqual(
            build_headers_dict(headers),
            {'Authorization': 'Bearer token'},
        )

    def test_format_json_body_valid_and_invalid(self):
        self.assertEqual(
            format_json_body('{"a":1,"b":[2,3]}'),
            '{\n  "a": 1,\n  "b": [\n    2,\n    3\n  ]\n}',
        )
        with self.assertRaises(json.JSONDecodeError):
            format_json_body('{bad json')

    def test_validate_request_valid(self):
        cfg = RequestConfig(
            method='POST',
            url='https://api.example.com/users',
            headers=[KeyValueEntry('Content-Type', 'application/json')],
            body_mode='json',
            body='{"name": "Ada"}',
        )
        self.assertEqual(validate_request(cfg), [])

    def test_validate_request_errors(self):
        empty_url = RequestConfig(url='   ')
        self.assertIn('URL is required.', validate_request(empty_url))

        bad_scheme = RequestConfig(url='ftp://example.com')
        self.assertTrue(
            any('http://' in msg for msg in validate_request(bad_scheme)),
        )

        bad_json = RequestConfig(
            url='https://api.example.com',
            body_mode='json',
            body='{invalid}',
        )
        self.assertTrue(
            any('Invalid JSON' in msg for msg in validate_request(bad_json)),
        )

        bad_header = RequestConfig(
            url='https://api.example.com',
            headers=[KeyValueEntry('Bad Header:', '123')],
        )
        self.assertTrue(
            any('cannot contain spaces or colons' in msg for msg in validate_request(bad_header)),
        )


if __name__ == '__main__':
    unittest.main()
