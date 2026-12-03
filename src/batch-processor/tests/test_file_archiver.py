import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from batch_processor.config import ProcessedFileAction
from batch_processor.exceptions import FileHandlingException
from batch_processor.files.file_archiver import FileArchiver

NOW = datetime(2026, 12, 3, 1, 0, tzinfo=ZoneInfo("Europe/Vienna"))


class FileArchiverTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.input_dir = root / "input"
        self.archive_dir = root / "archive"
        self.error_dir = root / "error"
        self.input_dir.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def archiver(self, action=ProcessedFileAction.ARCHIVE, error_dir="default"):
        error_dir = self.error_dir if error_dir == "default" else error_dir
        return FileArchiver(action, self.archive_dir, error_dir, clock=lambda: NOW)

    def write(self, name, content="<accessLog/>"):
        path = self.input_dir / name
        path.write_text(content, encoding="utf-8")
        return path

    def test_prepare_creates_archive_and_error_folders(self):
        self.archiver().prepare()
        self.assertTrue(self.archive_dir.is_dir())
        self.assertTrue(self.error_dir.is_dir())

    def test_prepare_does_not_create_archive_folder_when_files_are_deleted(self):
        self.archiver(ProcessedFileAction.DELETE, error_dir=None).prepare()
        self.assertFalse(self.archive_dir.exists())

    def test_prepare_reports_folder_that_cannot_be_created(self):
        self.archive_dir.write_text("a file, not a folder")
        with self.assertRaisesRegex(FileHandlingException, "Could not create folder"):
            self.archiver().prepare()

    def test_processed_file_is_moved_to_a_folder_per_day(self):
        path = self.write("a.xml", "content")

        with self.assertLogs("batch_processor.files.file_archiver", level="INFO"):
            self.archiver().handle_processed(path)

        archived = self.archive_dir / "2026-12-03" / "a.xml"
        self.assertFalse(path.exists())
        self.assertEqual("content", archived.read_text(encoding="utf-8"))

    def test_existing_archived_file_is_never_overwritten(self):
        day_dir = self.archive_dir / "2026-12-03"
        day_dir.mkdir(parents=True)
        (day_dir / "a.xml").write_text("first delivery", encoding="utf-8")
        (day_dir / "a_1.xml").write_text("second delivery", encoding="utf-8")

        self.archiver().handle_processed(self.write("a.xml", "third delivery"))

        self.assertEqual("first delivery", (day_dir / "a.xml").read_text(encoding="utf-8"))
        self.assertEqual("third delivery", (day_dir / "a_2.xml").read_text(encoding="utf-8"))

    def test_too_many_files_with_the_same_name_raise(self):
        with patch("batch_processor.files.file_archiver._MAX_NAME_SUFFIX", 2):
            day_dir = self.archive_dir / "2026-12-03"
            day_dir.mkdir(parents=True)
            (day_dir / "a.xml").touch()
            (day_dir / "a_1.xml").touch()
            with self.assertRaisesRegex(FileHandlingException, "Too many files"):
                self.archiver().handle_processed(self.write("a.xml"))

    def test_processed_file_is_deleted(self):
        path = self.write("a.xml")
        self.archiver(ProcessedFileAction.DELETE).handle_processed(path)
        self.assertFalse(path.exists())
        self.assertFalse(self.archive_dir.exists())

    def test_delete_error_raises(self):
        with self.assertRaisesRegex(FileHandlingException, "Could not delete"):
            self.archiver(ProcessedFileAction.DELETE).handle_processed(self.input_dir / "missing.xml")

    def test_processed_file_is_kept(self):
        path = self.write("a.xml")
        self.archiver(ProcessedFileAction.KEEP).handle_processed(path)
        self.assertTrue(path.exists())

    def test_move_error_raises(self):
        with self.assertRaisesRegex(FileHandlingException, "Could not move 'missing.xml'"):
            self.archiver().handle_processed(self.input_dir / "missing.xml")

    def test_rejected_file_is_moved_to_the_error_folder_with_a_note(self):
        path = self.write("broken.xml", "<accessLog>")

        self.archiver().handle_rejected(path, "Not well-formed XML")

        moved = self.error_dir / "2026-12-03" / "broken.xml"
        note = self.error_dir / "2026-12-03" / "broken.xml.error.txt"
        self.assertFalse(path.exists())
        self.assertEqual("<accessLog>", moved.read_text(encoding="utf-8"))
        self.assertIn("rejected: Not well-formed XML", note.read_text(encoding="utf-8"))

    def test_rejected_file_stays_without_error_folder(self):
        path = self.write("broken.xml")
        self.archiver(error_dir=None).handle_rejected(path, "invalid")
        self.assertTrue(path.exists())

    def test_note_that_cannot_be_written_only_logs_a_warning(self):
        path = self.write("broken.xml")
        with patch.object(Path, "write_text", side_effect=OSError("disk full")), \
                self.assertLogs("batch_processor.files.file_archiver", level="WARNING"):
            self.archiver().handle_rejected(path, "invalid")
        self.assertTrue((self.error_dir / "2026-12-03" / "broken.xml").exists())


if __name__ == "__main__":
    unittest.main()
