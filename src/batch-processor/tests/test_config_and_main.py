import signal
import tempfile
import unittest
from datetime import time
from pathlib import Path
from zoneinfo import ZoneInfo
from unittest.mock import MagicMock, patch

import psycopg

from batch_processor import __main__ as entry
from batch_processor.config import ProcessedFileAction, Settings, load_settings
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

    def test_schedule_and_file_handling_defaults(self):
        settings = load_settings(BASE_ENV)
        self.assertEqual((time(1, 0),), settings.schedule_times)
        self.assertEqual(ZoneInfo("Europe/Vienna"), settings.timezone)
        self.assertEqual(("*.xml",), settings.file_patterns)
        self.assertEqual(ProcessedFileAction.ARCHIVE, settings.processed_action)
        self.assertEqual(Path("/data/archive"), settings.archive_dir)
        self.assertEqual(Path("/data/error"), settings.error_dir)
        self.assertFalse(settings.run_on_startup)
        self.assertFalse(settings.run_once)

    def test_schedule_and_file_handling_from_environment(self):
        settings = load_settings(dict(
            BASE_ENV, BATCH_SCHEDULE=" 13:30, 01:00,01:00 ", BATCH_TIMEZONE="UTC", BATCH_RUN_ON_STARTUP="yes",
            BATCH_RUN_ONCE="1", BATCH_FILE_PATTERNS="access-log-*.xml, *.log.xml, access-log-*.xml",
            BATCH_PROCESSED_ACTION="DELETE", BATCH_ARCHIVE_DIR="/arch", BATCH_ERROR_DIR=""))
        self.assertEqual((time(1, 0), time(13, 30)), settings.schedule_times)  # sorted, without duplicates
        self.assertEqual("UTC", settings.timezone.key)
        self.assertTrue(settings.run_on_startup)
        self.assertTrue(settings.run_once)
        self.assertEqual(("access-log-*.xml", "*.log.xml"), settings.file_patterns)
        self.assertEqual(ProcessedFileAction.DELETE, settings.processed_action)
        self.assertEqual(Path("/arch"), settings.archive_dir)
        self.assertIsNone(settings.error_dir)

    def test_invalid_schedule_values_raise(self):
        for value in ("1:00", "24:00", "01:60", "daily", "0 1 * * *", " , "):
            with self.subTest(value=value), self.assertRaisesRegex(ConfigurationException, "BATCH_SCHEDULE"):
                load_settings(dict(BASE_ENV, BATCH_SCHEDULE=value))

    def test_invalid_timezone_raises(self):
        for value in ("Mars/Olympus", "../etc/passwd", "/etc/localtime"):
            with self.subTest(value=value), self.assertRaisesRegex(ConfigurationException, "BATCH_TIMEZONE"):
                load_settings(dict(BASE_ENV, BATCH_TIMEZONE=value))

    def test_file_patterns_with_paths_raise(self):
        for value in ("../*.xml", "sub/*.xml", "sub\\*.xml", "", " , "):
            with self.subTest(value=value), self.assertRaisesRegex(ConfigurationException, "BATCH_FILE_PATTERNS"):
                load_settings(dict(BASE_ENV, BATCH_FILE_PATTERNS=value))

    def test_invalid_processed_action_raises(self):
        with self.assertRaisesRegex(ConfigurationException, "BATCH_PROCESSED_ACTION must be one of archive, delete, keep"):
            load_settings(dict(BASE_ENV, BATCH_PROCESSED_ACTION="move"))

    def test_invalid_boolean_raises(self):
        with self.assertRaisesRegex(ConfigurationException, "BATCH_RUN_ONCE must be true or false"):
            load_settings(dict(BASE_ENV, BATCH_RUN_ONCE="maybe"))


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
        root = Path(self._tmp.name)
        self.input_dir = root / "input"
        self.input_dir.mkdir()
        self.env = dict(BASE_ENV, BATCH_INPUT_DIR=str(self.input_dir), BATCH_ARCHIVE_DIR=str(root / "archive"),
                        BATCH_ERROR_DIR=str(root / "error"))

    def tearDown(self):
        self._tmp.cleanup()

    def run_main(self, **overrides):
        with patch.dict("os.environ", dict(self.env, **overrides), clear=True):
            return entry.main()

    def test_invalid_configuration_returns_2(self):
        with patch.dict("os.environ", {}, clear=True), self.assertLogs("batch_processor", level="CRITICAL"):
            self.assertEqual(2, entry.main())

    def test_missing_input_folder_returns_2(self):
        with self.assertLogs("batch_processor", level="CRITICAL"):
            self.assertEqual(2, self.run_main(BATCH_INPUT_DIR=str(self.input_dir / "missing")))

    def test_archive_folder_equal_to_input_folder_returns_2(self):
        with self.assertLogs("batch_processor", level="CRITICAL") as logs:
            self.assertEqual(2, self.run_main(BATCH_ARCHIVE_DIR=str(self.input_dir)))
        self.assertTrue(any("must differ from the input folder" in l for l in logs.output))

    def test_archive_folder_that_cannot_be_created_returns_2(self):
        blocker = Path(self._tmp.name) / "blocker"
        blocker.write_text("a file")
        with self.assertLogs("batch_processor", level="CRITICAL"):
            self.assertEqual(2, self.run_main(BATCH_ARCHIVE_DIR=str(blocker / "archive")))

    @patch("batch_processor.__main__.ImportRunner")
    def test_run_once_success_returns_0(self, runner_cls):
        runner_cls.return_value.return_value = MagicMock()
        self.assertEqual(0, self.run_main(BATCH_RUN_ONCE="true"))
        runner_cls.return_value.assert_called_once()

    @patch("batch_processor.__main__.ImportRunner")
    def test_run_once_database_error_returns_1(self, runner_cls):
        runner_cls.return_value.return_value = None
        self.assertEqual(1, self.run_main(BATCH_RUN_ONCE="true"))

    @patch("batch_processor.__main__.signal.signal")
    @patch("batch_processor.__main__.Scheduler")
    @patch("batch_processor.__main__.ImportRunner")
    def test_scheduled_mode_starts_the_scheduler(self, runner_cls, scheduler_cls, signal_mock):
        self.assertEqual(0, self.run_main(BATCH_SCHEDULE="01:00,13:30", BATCH_TIMEZONE="Europe/Vienna",
                                          BATCH_RUN_ON_STARTUP="true"))

        schedule, task = scheduler_cls.call_args.args
        self.assertEqual((time(1, 0), time(13, 30)), tuple(schedule.times))
        self.assertEqual("Europe/Vienna", schedule.timezone.key)
        self.assertIs(runner_cls.return_value, task)
        scheduler_cls.return_value.run_forever.assert_called_once_with(run_immediately=True)
        self.assertEqual(2, signal_mock.call_count)  # SIGTERM and SIGINT

    @patch("batch_processor.__main__.signal.signal")
    @patch("batch_processor.__main__.Scheduler")
    @patch("batch_processor.__main__.ImportRunner")
    def test_signal_handler_stops_the_scheduler(self, _runner_cls, scheduler_cls, signal_mock):
        self.run_main()
        handler = signal_mock.call_args.args[1]

        with self.assertLogs("batch_processor", level="INFO"):
            handler(signal.SIGTERM, None)

        scheduler_cls.return_value.stop.assert_called_once()

if __name__ == "__main__":
    unittest.main()
