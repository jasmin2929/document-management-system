import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock

from batch_processor.batch_job import BatchJob
from batch_processor.exceptions import PersistenceException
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
        self.assertTrue(any("Batch run finished: 2 file(s) imported, 0 failed, 2 entries stored" in l for l in logs.output))

    def test_invalid_file_is_skipped_and_others_are_still_imported(self):
        broken = self.write("broken.xml", "<accessLog>")
        valid = self.write("valid.xml", VALID.format(id=1))

        with self.assertLogs("batch_processor.batch_job", level="ERROR") as logs:
            result = self.job.run()

        self.assertEqual([valid], result.processed_files)
        self.assertEqual([broken], result.failed_files)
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


if __name__ == "__main__":
    unittest.main()
