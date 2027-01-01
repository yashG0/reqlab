"""Unit tests for SQLite database migrations and repository CRUD."""

import tempfile
from pathlib import Path
import unittest

from src.core.request_builder import KeyValueEntry, RequestConfig
from src.database.connection import SCHEMA_VERSION
from src.database.models import SavedRequest
from src.database.repository import ReqLabRepository


class TestDatabaseRepository(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / 'reqlab.db'
        self.repo = ReqLabRepository(self.db_path)

    def tearDown(self):
        self.repo.close()
        self._tmpdir.cleanup()

    def test_schema_version_initialized(self):
        self.assertEqual(self.repo.schema_version(), SCHEMA_VERSION)

    def test_collections_and_folders_crud(self):
        root = self.repo.create_collection('My APIs')
        child = self.repo.create_collection('Users', parent_id=root.id)

        cols = self.repo.list_collections()
        self.assertEqual(len(cols), 2)
        self.assertEqual(child.parent_id, root.id)

        self.repo.rename_collection(root.id, 'Core APIs')
        renamed = [c for c in self.repo.list_collections() if c.id == root.id][0]
        self.assertEqual(renamed.name, 'Core APIs')

        # Deleting parent cascades to subfolder
        self.repo.delete_collection(root.id)
        self.assertEqual(self.repo.list_collections(), [])

    def test_saved_request_crud_and_duplicate(self):
        col = self.repo.create_collection('Users')
        req = SavedRequest(
            id=None,
            collection_id=col.id,
            name='List Users',
            method='GET',
            url='https://api.example.com/users',
            params=[KeyValueEntry('page', '1', True)],
            headers=[KeyValueEntry('Accept', 'application/json', True)],
            body_mode='none',
            body='',
            auth_config={'type': 'none'},
        )
        saved = self.repo.save_request(req)
        self.assertIsNotNone(saved.id)

        loaded = self.repo.get_request(saved.id)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.name, 'List Users')
        self.assertEqual(loaded.params[0].key, 'page')
        self.assertEqual(loaded.headers[0].key, 'Accept')

        self.repo.rename_request(saved.id, 'Get All Users')
        self.assertEqual(self.repo.get_request(saved.id).name, 'Get All Users')

        dup = self.repo.duplicate_request(saved.id)
        self.assertIsNotNone(dup)
        self.assertNotEqual(dup.id, saved.id)
        self.assertEqual(dup.name, 'Get All Users (Copy)')

        # Deleting collection leaves requests unsorted (SET NULL)
        self.repo.delete_collection(col.id)
        self.assertIsNone(self.repo.get_request(saved.id).collection_id)

        self.repo.delete_request(saved.id)
        self.assertIsNone(self.repo.get_request(saved.id))

    def test_history_record_reopen_delete_clear(self):
        cfg = RequestConfig(
            method='POST',
            url='https://api.example.com/items',
            params=[KeyValueEntry('v', '2')],
            headers=[KeyValueEntry('X-Trace', 'abc')],
            body_mode='json',
            body='{"title": "test"}',
        )
        e1 = self.repo.record_history(cfg, status_code=201, elapsed_ms=88.5, size_bytes=64)
        e2 = self.repo.record_history(cfg, error_message='Request timed out')

        history = self.repo.list_history()
        self.assertEqual(len(history), 2)
        # Most recent first
        self.assertEqual(history[0].id, e2.id)
        self.assertEqual(history[1].status_code, 201)

        reopened = history[1].to_request_config()
        self.assertEqual(reopened.method, 'POST')
        self.assertEqual(reopened.body, '{"title": "test"}')

        self.repo.delete_history_entry(e1.id)
        self.assertEqual(len(self.repo.list_history()), 1)

        self.repo.clear_history()
        self.assertEqual(self.repo.list_history(), [])

    def test_environments_crud_and_active_flag(self):
        dev = self.repo.create_environment('Development', {'base_url': 'http://localhost:8000'})
        staging = self.repo.create_environment('Staging', {'base_url': 'https://staging.example.com'})
        self.assertIsNone(self.repo.get_active_environment())

        self.repo.set_active_environment(dev.id)
        self.assertEqual(self.repo.get_active_environment().name, 'Development')

        self.repo.set_active_environment(staging.id)
        self.assertEqual(self.repo.get_active_environment().name, 'Staging')

        self.repo.update_environment(staging.id, 'Staging EU', {'base_url': 'https://eu.staging.example.com'})
        updated = self.repo.get_active_environment()
        self.assertEqual(updated.name, 'Staging EU')
        self.assertEqual(updated.variables['base_url'], 'https://eu.staging.example.com')

        self.repo.delete_environment(staging.id)
        self.assertIsNone(self.repo.get_active_environment())
        self.assertEqual(len(self.repo.list_environments()), 1)

    def test_record_history_masks_sensitive_headers_params_and_body(self):
        cfg = RequestConfig(
            method='POST',
            url='https://api.example.com/oauth/token',
            params=[
                KeyValueEntry('token', 'param-secret-123'),
                KeyValueEntry('page', '1'),
                KeyValueEntry('api_key', '{{env_key}}'),
            ],
            headers=[
                KeyValueEntry('Authorization', 'Bearer raw-jwt-secret'),
                KeyValueEntry('Cookie', 'session=abc123'),
                KeyValueEntry('X-API-Key', 'xkey-999'),
                KeyValueEntry('Accept', 'application/json'),
            ],
            body_mode='json',
            body='{"username":"ada","password":"pw-secret","client_secret":"cs-456","nested":{"token":"tok-789"}}',
        )
        self.repo.record_history(cfg, status_code=200)
        entry = self.repo.list_history()[0]
        hdrs = {h.key: h.value for h in entry.headers}
        params = {p.key: p.value for p in entry.params}

        # Sensitive values must NOT appear anywhere in stored history
        self.assertNotIn('raw-jwt-secret', hdrs['Authorization'])
        self.assertNotIn('abc123', hdrs['Cookie'])
        self.assertNotIn('xkey-999', hdrs['X-API-Key'])
        self.assertEqual(hdrs['Accept'], 'application/json')

        self.assertNotIn('param-secret-123', params['token'])
        self.assertEqual(params['page'], '1')
        self.assertEqual(params['api_key'], '{{env_key}}')

        self.assertNotIn('pw-secret', entry.body)
        self.assertNotIn('cs-456', entry.body)
        self.assertNotIn('tok-789', entry.body)
        self.assertIn('ada', entry.body)

    def test_save_request_stores_sensitive_values_in_keyring_and_migrates_existing_rows(self):
        import sqlite3

        class FakeSecrets:
            def __init__(self):
                self.data = {}

            def store_secret(self, ref_key, secret, label=''):
                self.data[ref_key] = secret
                return True

            def get_secret(self, ref_key):
                return self.data.get(ref_key)

            def delete_secret(self, ref_key):
                self.data.pop(ref_key, None)
                return True

        fake_secrets = FakeSecrets()
        req = SavedRequest(
            id=None,
            collection_id=None,
            name='Login',
            method='POST',
            url='https://api.example.com/login',
            params=[KeyValueEntry('token', 'saved-param-tok')],
            headers=[KeyValueEntry('Authorization', 'Bearer saved-header-tok')],
            body_mode='form',
            body='username=ada\npassword=saved-body-pw\nclient_secret=saved-cs',
        )
        saved = self.repo.save_request(req, secrets=fake_secrets)

        # Raw SQLite row must NOT contain any plaintext secret
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                'SELECT params_json, headers_json, body FROM requests WHERE id = ?',
                (saved.id,),
            ).fetchone()
        raw_blob = ' '.join(row)
        for secret in ('saved-param-tok', 'saved-header-tok', 'saved-body-pw', 'saved-cs'):
            self.assertNotIn(secret, raw_blob)
        self.assertTrue(fake_secrets.data)

        # Loading with secrets restores original values
        loaded = self.repo.get_request(saved.id, secrets=fake_secrets)
        self.assertEqual(loaded.params[0].value, 'saved-param-tok')
        self.assertEqual(loaded.headers[0].value, 'Bearer saved-header-tok')
        self.assertIn('saved-body-pw', loaded.body)
        self.assertIn('saved-cs', loaded.body)

        # Simulate legacy plaintext DB rows and run backup-first migration
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO history (method, url, params_json, headers_json, body_mode, body, auth_config_json, executed_at)
                VALUES ('POST', 'https://api.example.com/old', '[{"key":"token","value":"old-h-tok","enabled":true}]',
                        '[{"key":"Authorization","value":"Bearer old-h-hdr","enabled":true}]',
                        'json', '{"password":"old-h-pw"}', '{}', '2026-01-01T00:00:00+00:00')
                """
            )
            conn.execute(
                """
                INSERT INTO requests (name, method, url, params_json, headers_json, body_mode, body, auth_config_json, created_at, updated_at)
                VALUES ('Legacy', 'POST', 'https://api.example.com/legacy', '[]',
                        '[{"key":"X-API-Key","value":"old-r-key","enabled":true}]',
                        'json', '{"client_secret":"old-r-cs"}', '{}', '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')
                """
            )
            conn.commit()

        migrated = self.repo.migrate_plaintext_secrets(secrets=fake_secrets)
        self.assertGreaterEqual(migrated['history_masked'], 1)
        self.assertGreaterEqual(migrated['requests_migrated'], 1)
        self.assertTrue((self.db_path.parent / 'reqlab.db.bak').exists())

        with sqlite3.connect(self.db_path) as conn:
            all_hist = str(conn.execute('SELECT params_json, headers_json, body FROM history').fetchall())
            all_req = str(conn.execute('SELECT params_json, headers_json, body FROM requests').fetchall())
        for secret in ('old-h-tok', 'old-h-hdr', 'old-h-pw'):
            self.assertNotIn(secret, all_hist)
        for secret in ('old-r-key', 'old-r-cs'):
            self.assertNotIn(secret, all_req)


if __name__ == '__main__':
    unittest.main()
