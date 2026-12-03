import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock

from batch_processor.batch_job import BatchJob
from batch_processor.exceptions import FileHandlingException, PersistenceException
from batch_processor.parsing.access_log_parser import AccessLogParser

VALID = '<accessLog sourceSystem="portal" date="2026-11-29"><entry documentId="{id}" accessCount="3"/></accessLog>'


class BatchJobTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.input_dir = Path(self._tmp.name)
        self.repository = MagicMock()
        self.repository.unknown_document_ids.return_value = set()
        self.repository.save.side_effect = lambda log, name: len(log.entries)
        self.job = BatchJob(self.input_dir, AccessLogParser(), self.repository)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, name, content):
        path = self.input_dir / name
        path.write_text(content, encoding="utf-8")
        return path

    def test_all_valid_files_are_imported_in_name_order(self):
        second = self.write("b.xml", VALID.format(id=2))
        first = self.write("a.xml", VALID.format(id=1))

        with self.assertLogs("batch_processor.batch_job", level="INFO") as logs:
            result = self.job.run()

        self.assertEqual([first, second], result.processed_files)
        self.assertEqual([], result.failed_files)
        self.assertEqual(2, result.entries_stored)
        self.assertEqual(["a.xml", "b.xml"], [c.args[1] for c in self.repository.save.call_args_list])
        self.assertTrue(any("Batch run finished: 2 file(s) imported, 0 rejected, 0 failed, 2 entries stored" in l for l in logs.output))

    def test_invalid_file_is_skipped_and_others_are_still_imported(self):
        broken = self.write("broken.xml", "<accessLog>")
        valid = self.write("valid.xml", VALID.format(id=1))

        with self.assertLogs("batch_processor.batch_job", level="ERROR") as logs:
            result = self.job.run()

        self.assertEqual([valid], result.processed_files)
        self.assertEqual([broken], result.rejected_files)
        self.assertEqual([], result.failed_files)
        self.assertTrue(any("Rejected 'broken.xml'" in l for l in logs.output))

    def test_database_error_marks_file_as_failed(self):
        failing = self.write("a.xml", VALID.format(id=1))
        self.repository.save.side_effect = PersistenceException("connection lost")

        with self.assertLogs("batch_processor.batch_job", level="ERROR"):
            result = self.job.run()

        self.assertEqual([failing], result.failed_files)
        self.assertEqual(0, result.entries_stored)

    def test_other_files_and_folders_are_ignored(self):
        self.write("notes.txt", "not an access log")
        (self.input_dir / "archive.xml").mkdir()

        result = self.job.run()

        self.assertEqual([], result.processed_files + result.failed_files)
        self.repository.save.assert_not_called()

    def test_unknown_document_ids_are_logged_but_still_stored(self):
        self.write("a.xml", VALID.format(id=99))
        self.repository.unknown_document_ids.return_value = {99}

        with self.assertLogs("batch_processor.batch_job", level="WARNING") as logs:
            result = self.job.run()

        self.assertEqual(1, result.entries_stored)
        self.assertTrue(any("1 document ID(s) unknown" in l for l in logs.output))

    def test_file_name_with_line_break_cannot_forge_log_lines(self):
        if os.name == "nt":
            self.skipTest("Windows does not allow line breaks in file names")
        self.write("evil\nINFO fake entry.xml", "<broken")

        with self.assertLogs("batch_processor.batch_job", level="ERROR") as logs:
            self.job.run()

        self.assertFalse(any("\n" in line for line in logs.output))

    def test_symlink_is_not_followed(self):
        target = self.write("target.txt", VALID.format(id=1))
        try:
            (self.input_dir / "link.xml").symlink_to(target)
        except OSError:
            self.skipTest("symlinks not permitted on this system")

        with self.assertLogs("batch_processor.batch_job", level="WARNING"):
            result = self.job.run()

        self.assertEqual([], result.processed_files)

    def test_unreadable_file_is_marked_as_failed(self):
        path = self.write("a.xml", VALID.format(id=1))
        parser = MagicMock()
        parser.parse.side_effect = PermissionError("denied")
        job = BatchJob(self.input_dir, parser, self.repository)

        with self.assertLogs("batch_processor.batch_job", level="ERROR"):
            result = job.run()

        self.assertEqual([path], result.failed_files)

    def test_saved_values_come_from_the_file(self):
        self.write("a.xml", VALID.format(id=4))

        self.job.run()

        saved_log = self.repository.save.call_args.args[0]
        self.assertEqual(("portal", date(2026, 11, 29), 4, 3),
                         (saved_log.source_system, saved_log.access_date,
                          saved_log.entries[0].document_id, saved_log.entries[0].access_count))

    def test_only_files_matching_the_configured_patterns_are_imported(self):
        wanted = self.write("access-log-portal.xml", VALID.format(id=1))
        also_wanted = self.write("export.log.xml", VALID.format(id=2))
        self.write("other.xml", VALID.format(id=3))
        self.write("ACCESS-LOG-upper.xml", VALID.format(id=4))  # patterns are case-sensitive on every OS
        job = BatchJob(self.input_dir, AccessLogParser(), self.repository,
                       file_patterns=("access-log-*.xml", "*.log.xml"))

        result = job.run()

        self.assertEqual([wanted, also_wanted], result.processed_files)

    def test_files_in_subfolders_are_not_picked_up(self):
        (self.input_dir / "2026-12-01").mkdir()
        (self.input_dir / "2026-12-01" / "old.xml").write_text(VALID.format(id=1), encoding="utf-8")

        result = self.job.run()

        self.assertEqual([], result.processed_files)

    def test_imported_file_is_handed_to_the_archiver(self):
        path = self.write("a.xml", VALID.format(id=1))
        archiver = MagicMock()
        job = BatchJob(self.input_dir, AccessLogParser(), self.repository, archiver=archiver)

        job.run()

        archiver.handle_processed.assert_called_once_with(path)
        archiver.handle_rejected.assert_not_called()

    def test_rejected_file_is_handed_to_the_archiver_with_the_reason(self):
        path = self.write("broken.xml", "<accessLog>")
        archiver = MagicMock()
        job = BatchJob(self.input_dir, AccessLogParser(), self.repository, archiver=archiver)

        with self.assertLogs("batch_processor.batch_job", level="ERROR"):
            job.run()

        archiver.handle_rejected.assert_called_once()
        self.assertEqual(path, archiver.handle_rejected.call_args.args[0])
        self.assertIn("Not well-formed XML", archiver.handle_rejected.call_args.args[1])

    def test_file_with_database_error_stays_in_place_for_a_retry(self):
        self.write("a.xml", VALID.format(id=1))
        self.repository.save.side_effect = PersistenceException("connection lost")
        archiver = MagicMock()
        job = BatchJob(self.input_dir, AccessLogParser(), self.repository, archiver=archiver)

        with self.assertLogs("batch_processor.batch_job", level="ERROR"):
            result = job.run()

        archiver.handle_processed.assert_not_called()
        archiver.handle_rejected.assert_not_called()
        self.assertEqual(1, len(result.failed_files))

    def test_archive_error_keeps_the_import_and_is_reported(self):
        path = self.write("a.xml", VALID.format(id=1))
        archiver = MagicMock()
        archiver.handle_processed.side_effect = FileHandlingException("disk full")
        job = BatchJob(self.input_dir, AccessLogParser(), self.repository, archiver=archiver)

        with self.assertLogs("batch_processor.batch_job", level="WARNING") as logs:
            result = job.run()

        self.assertEqual([path], result.processed_files)
        self.assertEqual([path], result.unarchived_files)
        self.assertEqual(1, result.entries_stored)
        self.assertTrue(any("could not archive/remove" in l for l in logs.output))

    def test_error_while_moving_a_rejected_file_is_logged(self):
        self.write("broken.xml", "<accessLog>")
        archiver = MagicMock()
        archiver.handle_rejected.side_effect = FileHandlingException("read-only")
        job = BatchJob(self.input_dir, AccessLogParser(), self.repository, archiver=archiver)

        with self.assertLogs("batch_processor.batch_job", level="ERROR") as logs:
            result = job.run()

        self.assertEqual(1, len(result.rejected_files))
        self.assertTrue(any("Could not move rejected file" in l for l in logs.output))


if __name__ == "__main__":
    unittest.main()
