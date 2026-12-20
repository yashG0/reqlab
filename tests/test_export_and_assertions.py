"""Unit tests for export/import services, form/multipart bodies, and assertions."""

import json
import tempfile
from pathlib import Path
import unittest

from src.core.assertions import AssertionRule, evaluate_assertions
from src.core.http_client import ResponseData, prepare_request_kwargs
from src.core.request_builder import KeyValueEntry, RequestConfig
from src.database.models import Collection, SavedRequest
from src.services.export_service import (
    export_collection_json,
    export_request_to_curl,
    import_collection_json,
    parse_curl,
)


class TestExportAndAssertions(unittest.TestCase):
    def test_parse_curl_post_json(self):
        cmd = (
            'curl -X POST https://api.example.com/users '
            '-H "Content-Type: application/json" '
            '-H "X-Token: abc" '
            '-d \'{"name": "Ada"}\''
        )
        cfg = parse_curl(cmd)
        self.assertEqual(cfg.method, 'POST')
        self.assertEqual(cfg.url, 'https://api.example.com/users')
        self.assertEqual(cfg.body_mode, 'json')
        self.assertEqual(cfg.body, '{"name": "Ada"}')
        self.assertEqual(len(cfg.headers), 2)

    def test_export_request_to_curl_roundtrip(self):
        cfg = RequestConfig(
            method='PUT',
            url='https://api.example.com/items/1',
            params=[KeyValueEntry('dry_run', '1')],
            headers=[KeyValueEntry('Accept', 'application/json')],
            body_mode='json',
            body='{"ok": true}',
        )
        cmd = export_request_to_curl(cfg)
        reparsed = parse_curl(cmd)
        self.assertEqual(reparsed.method, 'PUT')
        self.assertEqual(reparsed.url, 'https://api.example.com/items/1?dry_run=1')
        self.assertEqual(reparsed.body_mode, 'json')
        self.assertEqual(reparsed.body, '{"ok": true}')

    def test_export_and_import_native_collection(self):
        cols = [Collection(id=1, name='Users')]
        reqs = [
            SavedRequest(
                id=10,
                collection_id=1,
                name='List Users',
                method='GET',
                url='https://api.example.com/users',
                params=[KeyValueEntry('page', '1')],
            )
        ]
        raw = export_collection_json(cols, reqs)
        col_names, imported_reqs = import_collection_json(raw)
        self.assertEqual(col_names, ['Users'])
        self.assertEqual(len(imported_reqs), 1)
        self.assertEqual(imported_reqs[0]['collection_name'], 'Users')
        self.assertEqual(imported_reqs[0]['method'], 'GET')

    def test_export_redacts_sensitive_plaintext_headers_only(self):
        from src.core.variables import is_sensitive_plaintext_header

        self.assertTrue(is_sensitive_plaintext_header('Authorization', 'Bearer sk-live-123'))
        self.assertTrue(is_sensitive_plaintext_header('x-api-key', 'secret-key'))
        self.assertFalse(is_sensitive_plaintext_header('Authorization', 'Bearer {{api_token}}'))
        self.assertFalse(is_sensitive_plaintext_header('Content-Type', 'application/json'))

        cols = [Collection(id=1, name='Auth')]
        reqs = [
            SavedRequest(
                id=2,
                collection_id=1,
                name='Secure Call',
                method='GET',
                url='https://api.example.com/me',
                headers=[
                    KeyValueEntry('Authorization', 'Bearer raw-secret-value'),
                    KeyValueEntry('X-Api-Key', '{{my_key}}'),
                    KeyValueEntry('Accept', 'application/json'),
                ],
            )
        ]
        redacted = json.loads(export_collection_json(cols, reqs, redact_sensitive=True))
        hdrs = {h['key']: h['value'] for h in redacted['requests'][0]['headers']}
        self.assertEqual(hdrs['Authorization'], '{{REDACTED}}')
        self.assertEqual(hdrs['X-Api-Key'], '{{my_key}}')
        self.assertEqual(hdrs['Accept'], 'application/json')

        unredacted = json.loads(export_collection_json(cols, reqs, redact_sensitive=False))
        hdrs_raw = {h['key']: h['value'] for h in unredacted['requests'][0]['headers']}
        self.assertEqual(hdrs_raw['Authorization'], 'Bearer raw-secret-value')

    def test_import_postman_v2_collection(self):
        postman = {
            'info': {
                'name': 'Demo API',
                'schema': 'https://schema.getpostman.com/json/collection/v2.1.0/collection.json',
            },
            'item': [
                {
                    'name': 'Create User',
                    'request': {
                        'method': 'POST',
                        'header': [{'key': 'Content-Type', 'value': 'application/json'}],
                        'url': {'raw': 'https://api.example.com/users'},
                        'body': {'mode': 'raw', 'raw': '{"name":"Bob"}'},
                    },
                }
            ],
        }
        col_names, imported_reqs = import_collection_json(json.dumps(postman))
        self.assertEqual(col_names, ['Demo API'])
        self.assertEqual(imported_reqs[0]['method'], 'POST')
        self.assertEqual(imported_reqs[0]['body_mode'], 'json')

    def test_form_and_multipart_request_kwargs(self):
        form_cfg = RequestConfig(
            method='POST',
            url='https://api.example.com/login',
            body_mode='form',
            body='user=ada\nrole=admin',
        )
        form_kwargs = prepare_request_kwargs(form_cfg)
        self.assertEqual(form_kwargs['data'], {'user': 'ada', 'role': 'admin'})

        with tempfile.TemporaryDirectory() as tmpdir:
            sample = Path(tmpdir) / 'note.txt'
            sample.write_bytes(b'hello')
            mp_cfg = RequestConfig(
                method='POST',
                url='https://api.example.com/upload',
                body_mode='multipart',
                body=f'title=notes\nfile=@{sample}',
            )
            mp_kwargs = prepare_request_kwargs(mp_cfg)
            self.assertEqual(mp_kwargs['data'], {'title': 'notes'})
            self.assertIn('file', mp_kwargs['files'])
            mp_kwargs['files']['file'][1].close()

    def test_response_assertions(self):
        body = json.dumps({'user': {'name': 'Ada'}, 'items': [{'id': 42}]}).encode('utf-8')
        resp = ResponseData(
            status_code=200,
            reason_phrase='OK',
            headers=[('Content-Type', 'application/json')],
            body_bytes=body,
            body_text=body.decode('utf-8'),
            content_type='application/json',
            elapsed_ms=120.0,
            size_bytes=len(body),
            url='https://api.example.com/user',
        )
        rules = [
            AssertionRule('status', 'equals', '200'),
            AssertionRule('elapsed_ms', 'less_than', '500'),
            AssertionRule('header', 'contains', 'json', field_name='Content-Type'),
            AssertionRule('json_path', 'equals', 'Ada', field_name='user.name'),
            AssertionRule('json_path', 'equals', '42', field_name='items.0.id'),
            AssertionRule('body', 'not_contains', 'error'),
        ]
        results = evaluate_assertions(resp, rules)
        self.assertTrue(all(r.passed for r in results))


if __name__ == '__main__':
    unittest.main()
