"""Unit tests for core.chaining variable extraction."""

import json
import unittest

from src.core.chaining import ExtractionRule, extract_variables
from src.core.http_client import ResponseData


def _make_json_response(payload, headers=None):
    body = json.dumps(payload).encode('utf-8')
    return ResponseData(
        status_code=200,
        reason_phrase='OK',
        headers=headers or [('Content-Type', 'application/json')],
        body_bytes=body,
        body_text=body.decode('utf-8'),
        content_type='application/json',
        elapsed_ms=50.0,
        size_bytes=len(body),
        url='https://api.example.com/login',
    )


class TestChaining(unittest.TestCase):
    def test_extract_json_path_and_header(self):
        resp = _make_json_response(
            {'data': {'token': 'abc123', 'items': [{'id': 7}]}},
            headers=[('Content-Type', 'application/json'), ('X-Request-Id', 'req-99')],
        )
        rules = [
            ExtractionRule('json_path', 'data.token', 'auth_token'),
            ExtractionRule('json_path', 'data.items.0.id', 'item_id'),
            ExtractionRule('header', 'x-request-id', 'last_req_id'),
        ]
        results = extract_variables(resp, rules)
        self.assertTrue(all(r.found for r in results))
        self.assertEqual(results[0].value, 'abc123')
        self.assertEqual(results[1].value, '7')
        self.assertEqual(results[2].value, 'req-99')

    def test_missing_path_and_header(self):
        resp = _make_json_response({'ok': True})
        results = extract_variables(
            resp,
            [
                ExtractionRule('json_path', 'data.missing', 'x'),
                ExtractionRule('header', 'X-Missing', 'y'),
            ],
        )
        self.assertFalse(results[0].found)
        self.assertFalse(results[1].found)

    def test_invalid_json_handled(self):
        resp = ResponseData(
            status_code=200,
            reason_phrase='OK',
            headers=[],
            body_bytes=b'not json',
            body_text='not json',
            content_type='text/plain',
            elapsed_ms=10.0,
            size_bytes=8,
            url='https://api.example.com/text',
        )
        results = extract_variables(resp, [ExtractionRule('json_path', 'a.b', 'val')])
        self.assertFalse(results[0].found)
        self.assertIn('not valid JSON', results[0].message)

    def test_secret_flag_preserved_and_defaults_false(self):
        resp = _make_json_response({'token': 'shh-secret', 'user': 'yash'})
        rules = [
            ExtractionRule('json_path', 'token', 'auth_token', is_secret=True),
            ExtractionRule('json_path', 'user', 'username'),
        ]
        results = extract_variables(resp, rules)
        self.assertTrue(results[0].found)
        self.assertTrue(results[0].rule.is_secret)
        self.assertTrue(results[1].found)
        self.assertFalse(results[1].rule.is_secret)


if __name__ == '__main__':
    unittest.main()
