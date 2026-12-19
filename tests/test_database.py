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


if __name__ == '__main__':
    unittest.main()
