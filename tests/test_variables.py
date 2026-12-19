"""Unit tests for core.variables and authentication helpers."""

import base64
import unittest

from src.core.request_builder import KeyValueEntry, RequestConfig
from src.core.variables import (
    SECRET_MASK,
    apply_auth_to_config,
    find_unresolved_variables,
    mask_secret_value,
    resolve_request_config,
    substitute_variables,
)


class TestVariablesAndAuth(unittest.TestCase):
    def test_substitute_variables(self):
        env = {'base_url': 'https://api.example.com', 'version': 'v2'}
        result = substitute_variables('{{base_url}}/{{version}}/{{missing}}', env)
        self.assertEqual(result, 'https://api.example.com/v2/{{missing}}')

    def test_find_unresolved_variables(self):
        env = {'host': 'example.com'}
        missing = find_unresolved_variables('https://{{host}}/{{path}}/{{token}}/{{path}}', env)
        self.assertEqual(missing, ['path', 'token'])

    def test_resolve_request_config(self):
        cfg = RequestConfig(
            method='POST',
            url='{{base}}/users',
            params=[KeyValueEntry('env', '{{stage}}')],
            headers=[KeyValueEntry('X-Org', '{{org}}')],
            body_mode='json',
            body='{"org": "{{org}}"}',
        )
        env = {'base': 'https://dev.example.com', 'stage': 'dev', 'org': 'acme'}
        resolved = resolve_request_config(cfg, env)
        self.assertEqual(resolved.url, 'https://dev.example.com/users')
        self.assertEqual(resolved.params[0].value, 'dev')
        self.assertEqual(resolved.headers[0].value, 'acme')
        self.assertEqual(resolved.body, '{"org": "acme"}')
        # Original config unchanged
        self.assertEqual(cfg.url, '{{base}}/users')

    def test_mask_secret_value(self):
        self.assertEqual(mask_secret_value('super-secret'), SECRET_MASK)
        self.assertEqual(mask_secret_value(''), '')

    def test_bearer_auth_via_secret_lookup(self):
        cfg = RequestConfig(url='https://api.example.com')
        out = apply_auth_to_config(
            cfg,
            {'type': 'bearer', 'secret_ref': 'req:1'},
            secret_lookup=lambda ref: 'tok-123' if ref == 'req:1' else None,
        )
        self.assertEqual(out.headers[0].key, 'Authorization')
        self.assertEqual(out.headers[0].value, 'Bearer tok-123')

    def test_basic_auth(self):
        cfg = RequestConfig(url='https://api.example.com')
        out = apply_auth_to_config(
            cfg,
            {'type': 'basic', 'username': 'ada', '_password': 'secret'},
        )
        expected = base64.b64encode(b'ada:secret').decode('ascii')
        self.assertEqual(out.headers[0].key, 'Authorization')
        self.assertEqual(out.headers[0].value, f'Basic {expected}')

    def test_api_key_header_and_query(self):
        cfg = RequestConfig(url='https://api.example.com')
        header_out = apply_auth_to_config(
            cfg,
            {'type': 'api_key', 'key_name': 'X-API-Key', 'location': 'header', '_api_key': 'k1'},
        )
        self.assertEqual(header_out.headers[0].key, 'X-API-Key')
        self.assertEqual(header_out.headers[0].value, 'k1')

        query_out = apply_auth_to_config(
            cfg,
            {'type': 'api_key', 'key_name': 'api_key', 'location': 'query', '_api_key': 'k2'},
        )
        self.assertEqual(query_out.params[0].key, 'api_key')
        self.assertEqual(query_out.params[0].value, 'k2')


if __name__ == '__main__':
    unittest.main()
