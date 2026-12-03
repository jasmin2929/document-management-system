import unittest
from datetime import date
from unittest.mock import MagicMock

import psycopg

from batch_processor.exceptions import PersistenceException
from batch_processor.model import AccessEntry, AccessLog
from batch_processor.persistence.access_log_repository import (
    CREATE_TABLE,
    EXISTING_DOCUMENT_IDS,
    UPSERT,
    AccessLogRepository,
)

LOG = AccessLog("partner-portal", date(2026, 11, 29), (AccessEntry(5, 12), AccessEntry(7, 0)))


class AccessLogRepositoryTest(unittest.TestCase):
    def setUp(self):
        self.connection = MagicMock()
        self.cursor = self.connection.cursor.return_value.__enter__.return_value
        self.repository = AccessLogRepository(self.connection)

    def test_ensure_schema_creates_table_in_transaction(self):
        self.repository.ensure_schema()

        self.connection.transaction.assert_called_once()
        self.assertIn("CREATE TABLE IF NOT EXISTS document_access_log", self.connection.execute.call_args_list[0].args[0])
        self.assertEqual(CREATE_TABLE, self.connection.execute.call_args_list[0].args[0])

    def test_ensure_schema_database_error_raises_persistence_exception(self):
        self.connection.execute.side_effect = psycopg.OperationalError("permission denied")

        with self.assertRaisesRegex(PersistenceException, "document_access_log"):
            self.repository.ensure_schema()

    def test_save_upserts_all_entries_with_parameters_in_one_transaction(self):
        stored = self.repository.save(LOG, "access-log.xml")

        self.assertEqual(2, stored)
        self.connection.transaction.assert_called_once()
        self.cursor.executemany.assert_called_once_with(UPSERT, [
            (5, date(2026, 11, 29), "partner-portal", 12, "access-log.xml"),
            (7, date(2026, 11, 29), "partner-portal", 0, "access-log.xml"),
        ])

    def test_upsert_replaces_counts_instead_of_adding_them(self):
        self.assertIn("ON CONFLICT (document_id, access_date, source_system)", UPSERT)
        self.assertIn("access_count = EXCLUDED.access_count", UPSERT)

    def test_save_database_error_raises_persistence_exception(self):
        self.cursor.executemany.side_effect = psycopg.errors.CheckViolation("access_count >= 0")

        with self.assertRaisesRegex(PersistenceException, "access-log.xml"):
            self.repository.save(LOG, "access-log.xml")

    def test_unknown_document_ids_returns_ids_missing_in_documents_table(self):
        exists = MagicMock()
        exists.fetchone.return_value = (True,)
        self.connection.execute.side_effect = [exists, [(5,)]]

        self.assertEqual({7}, self.repository.unknown_document_ids([5, 7]))
        query, params = self.connection.execute.call_args_list[1].args
        self.assertEqual(EXISTING_DOCUMENT_IDS, query)
        self.assertCountEqual([5, 7], params[0])

    def test_unknown_document_ids_without_documents_table_returns_empty(self):
        missing = MagicMock()
        missing.fetchone.return_value = (False,)
        self.connection.execute.return_value = missing

        self.assertEqual(set(), self.repository.unknown_document_ids([5]))

    def test_unknown_document_ids_without_ids_does_not_query(self):
        self.assertEqual(set(), self.repository.unknown_document_ids([]))
        self.connection.execute.assert_not_called()

    def test_unknown_document_ids_database_error_raises_persistence_exception(self):
        self.connection.execute.side_effect = psycopg.OperationalError("gone")

        with self.assertRaises(PersistenceException):
            self.repository.unknown_document_ids([5])


if __name__ == "__main__":
    unittest.main()
