import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import psycopg

from batch_processor import __main__ as entry
from batch_processor.config import Settings, load_settings
from batch_processor.exceptions import ConfigurationException, PersistenceException
from batch_processor.logging_config import sanitize
from batch_processor.persistence import database

BASE_ENV = {"POSTGRES_USER": "dms_user", "POSTGRES_PASSWORD": "secret"}


class LoadSettingsTest(unittest.TestCase):
    def test_defaults(self):
        settings = load_settings(BASE_ENV)
        self.assertEqual("postgres-db", settings.postgres_host)
        self.assertEqual(5432, settings.postgres_port)
        self.assertEqual("dms_db", settings.postgres_db)
        self.assertEqual(Path("/data/input"), settings.input_dir)
        self.assertEqual(10 * 1024 * 1024, settings.max_file_bytes)

    def test_values_from_environment(self):
        settings = load_settings(dict(BASE_ENV, POSTGRES_HOST="db", POSTGRES_PORT="5433", BATCH_INPUT_DIR="/in",
                                      LOG_LEVEL="debug", BATCH_MAX_FILE_BYTES="2048"))
        self.assertEqual(("db", 5433, Path("/in"), "DEBUG", 2048),
                         (settings.postgres_host, settings.postgres_port, settings.input_dir,
                          settings.log_level, settings.max_file_bytes))

    def test_missing_password_raises(self):
        with self.assertRaisesRegex(ConfigurationException, "POSTGRES_PASSWORD"):
            load_settings({"POSTGRES_USER": "u"})

    def test_invalid_port_raises(self):
        with self.assertRaisesRegex(ConfigurationException, "POSTGRES_PORT must be an integer"):
            load_settings(dict(BASE_ENV, POSTGRES_PORT="abc"))

    def test_negative_retry_delay_raises(self):
        with self.assertRaisesRegex(ConfigurationException, "must not be negative"):
            load_settings(dict(BASE_ENV, POSTGRES_CONNECT_RETRY_DELAY="-1"))

    def test_invalid_retry_delay_raises(self):
        with self.assertRaisesRegex(ConfigurationException, "must be a number"):
            load_settings(dict(BASE_ENV, POSTGRES_CONNECT_RETRY_DELAY="soon"))

    def test_invalid_log_level_raises(self):
        with self.assertRaisesRegex(ConfigurationException, "LOG_LEVEL"):
            load_settings(dict(BASE_ENV, LOG_LEVEL="LOUD"))


class SanitizeTest(unittest.TestCase):
    def test_line_breaks_are_replaced(self):
        self.assertEqual("a.xml_INFO fake", sanitize("a.xml\nINFO fake"))

    def test_long_values_are_truncated(self):
        self.assertTrue(sanitize("x" * 300).endswith("...(truncated)"))


def settings(retries=3, input_dir="/data/input"):
    return Settings("db", 5432, "dms_db", "u", "p", Path(input_dir), connect_retries=retries, connect_retry_delay=0)


class ConnectTest(unittest.TestCase):
    def test_retries_until_database_is_up(self):
        connection = MagicMock()
        connector = MagicMock(side_effect=[psycopg.OperationalError("starting"), connection])
        sleep = MagicMock()

        with self.assertLogs("batch_processor.persistence.database", level="WARNING"):
            self.assertIs(connection, database.connect(settings(), connector, sleep))
        self.assertEqual(2, connector.call_count)
        self.assertTrue(connector.call_args.kwargs["autocommit"])

    def test_gives_up_after_max_retries(self):
        connector = MagicMock(side_effect=psycopg.OperationalError("down"))
        sleep = MagicMock()

        with self.assertLogs("batch_processor.persistence.database", level="WARNING"):
            with self.assertRaisesRegex(PersistenceException, "after 3 attempts"):
                database.connect(settings(retries=3), connector, sleep)
        self.assertEqual(2, sleep.call_count)


class MainTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.env = dict(BASE_ENV, BATCH_INPUT_DIR=self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_invalid_configuration_returns_2(self):
        with patch.dict("os.environ", {}, clear=True), self.assertLogs("batch_processor", level="CRITICAL"):
            self.assertEqual(2, entry.main())

    def test_missing_input_folder_returns_2(self):
        env = dict(BASE_ENV, BATCH_INPUT_DIR=str(Path(self._tmp.name) / "missing"))
        with patch.dict("os.environ", env, clear=True), self.assertLogs("batch_processor", level="CRITICAL"):
            self.assertEqual(2, entry.main())

    @patch("batch_processor.__main__.database.connect", side_effect=PersistenceException("db down"))
    def test_database_unreachable_returns_1(self, _connect):
        with patch.dict("os.environ", self.env, clear=True), self.assertLogs("batch_processor", level="CRITICAL"):
            self.assertEqual(1, entry.main())

    @patch("batch_processor.__main__.BatchJob")
    @patch("batch_processor.__main__.AccessLogRepository")
    @patch("batch_processor.__main__.database.connect")
    def test_successful_run_creates_schema_runs_job_and_returns_0(self, connect, repository_cls, job_cls):
        with patch.dict("os.environ", self.env, clear=True):
            self.assertEqual(0, entry.main())

        repository_cls.return_value.ensure_schema.assert_called_once()
        job_cls.return_value.run.assert_called_once()
        connect.return_value.__exit__.assert_called_once()  # connection closed

    @patch("batch_processor.__main__.AccessLogRepository")
    @patch("batch_processor.__main__.database.connect")
    def test_schema_error_returns_1(self, _connect, repository_cls):
        repository_cls.return_value.ensure_schema.side_effect = PersistenceException("no permission")
        with patch.dict("os.environ", self.env, clear=True), self.assertLogs("batch_processor", level="CRITICAL"):
            self.assertEqual(1, entry.main())


if __name__ == "__main__":
    unittest.main()
