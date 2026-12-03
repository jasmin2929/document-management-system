import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from batch_processor.batch_job import BatchResult
from batch_processor.config import Settings
from batch_processor.exceptions import PersistenceException
from batch_processor.import_runner import ImportRunner


class ImportRunnerTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.settings = Settings("db", 5432, "dms_db", "u", "p", Path(self._tmp.name),
                                 file_patterns=("access-log-*.xml",))
        self.connection = MagicMock()
        self.connect = MagicMock(return_value=self.connection)
        self.archiver = MagicMock()

    def tearDown(self):
        self._tmp.cleanup()

    def runner(self):
        return ImportRunner(self.settings, self.archiver, parser=MagicMock(), connect=self.connect)

    @patch("batch_processor.import_runner.BatchJob")
    @patch("batch_processor.import_runner.AccessLogRepository")
    def test_run_creates_schema_runs_job_and_closes_connection(self, repository_cls, job_cls):
        job_cls.return_value.run.return_value = BatchResult()

        result = self.runner()()

        self.assertIsInstance(result, BatchResult)
        repository_cls.return_value.ensure_schema.assert_called_once()
        # patterns and archiver from the configuration are handed to the job
        self.assertEqual(("access-log-*.xml",), job_cls.call_args.args[3])
        self.assertIs(self.archiver, job_cls.call_args.args[4])
        self.connection.__exit__.assert_called_once()

    @patch("batch_processor.import_runner.BatchJob")
    @patch("batch_processor.import_runner.AccessLogRepository")
    def test_every_run_opens_its_own_connection(self, _repository_cls, _job_cls):
        runner = self.runner()
        runner()
        runner()
        self.assertEqual(2, self.connect.call_count)
        self.assertEqual(2, self.connection.__exit__.call_count)

    def test_unreachable_database_returns_none(self):
        self.connect.side_effect = PersistenceException("db down")
        with self.assertLogs("batch_processor.import_runner", level="CRITICAL"):
            self.assertIsNone(self.runner()())

    @patch("batch_processor.import_runner.AccessLogRepository")
    def test_schema_error_returns_none_and_closes_connection(self, repository_cls):
        repository_cls.return_value.ensure_schema.side_effect = PersistenceException("no permission")
        with self.assertLogs("batch_processor.import_runner", level="CRITICAL"):
            self.assertIsNone(self.runner()())
        self.connection.__exit__.assert_called_once()


if __name__ == "__main__":
    unittest.main()
