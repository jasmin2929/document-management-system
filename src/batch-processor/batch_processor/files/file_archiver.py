import logging
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from batch_processor.config import ProcessedFileAction
from batch_processor.exceptions import FileHandlingException
from batch_processor.logging_config import sanitize

log = logging.getLogger(__name__)

# upper bound for "name_<n>.xml" when a file with the same name was already archived on the same day
_MAX_NAME_SUFFIX = 1000


class FileArchiver:
    """Decides what happens to an input file after the import.

    * imported files are archived to ``<archive_dir>/<YYYY-MM-DD>/``, deleted or kept (configurable)
    * rejected files (invalid content) are moved to ``<error_dir>/<YYYY-MM-DD>/`` together with a
      ``.error.txt`` note, so they are not rejected again on every run and an operator can see why

    Files are only handled after their transaction was committed. If moving a file fails afterwards,
    it stays in the input folder and is imported again on the next run, which is safe because the
    import is an upsert (idempotent).

    ``clock`` should return the time in the configured schedule time zone: otherwise a run at 01:00
    Vienna summer time (23:00 UTC) would be filed under the previous day.
    """

    def __init__(
        self,
        action: ProcessedFileAction,
        archive_dir: Path,
        error_dir: Optional[Path],
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self._action = action
        self._archive_dir = archive_dir
        self._error_dir = error_dir
        self._clock = clock

    def prepare(self) -> None:
        """Create the target folders up front, so a missing permission is reported at startup, not after the import."""
        folders = [self._error_dir] if self._error_dir else []
        if self._action is ProcessedFileAction.ARCHIVE:
            folders.append(self._archive_dir)
        for folder in folders:
            try:
                folder.mkdir(parents=True, exist_ok=True)
            except OSError as ex:
                raise FileHandlingException(f"Could not create folder {folder}: {ex}") from ex

    def handle_processed(self, path: Path) -> None:
        if self._action is ProcessedFileAction.ARCHIVE:
            target = self._move(path, self._archive_dir)
            log.info("Archived '%s' to %s", sanitize(path.name), sanitize(target))
        elif self._action is ProcessedFileAction.DELETE:
            try:
                path.unlink()
            except OSError as ex:
                raise FileHandlingException(f"Could not delete '{path.name}': {ex}") from ex
            log.info("Deleted '%s'", sanitize(path.name))
        # KEEP: nothing to do, the file is imported again on the next run

    def handle_rejected(self, path: Path, reason: str) -> None:
        if self._error_dir is None:
            # without an error folder the file stays and is reported again on every run
            return
        target = self._move(path, self._error_dir)
        note = target.with_name(target.name + ".error.txt")
        try:
            note.write_text(f"{self._clock().isoformat()} rejected: {reason}\n", encoding="utf-8")
        except OSError as ex:
            # the file itself was moved, a missing note is not worth failing for
            log.warning("Could not write error note for '%s': %s", sanitize(target.name), sanitize(ex))
        log.info("Moved rejected file '%s' to %s", sanitize(path.name), sanitize(target))

    def _move(self, path: Path, base_dir: Path) -> Path:
        # one subfolder per day keeps the archive browsable and makes old days easy to clean up
        day_dir = base_dir / self._clock().date().isoformat()
        try:
            day_dir.mkdir(parents=True, exist_ok=True)
            target = self._free_target(day_dir, path.name)
            # shutil.move renames atomically on the same file system and falls back to copy + delete otherwise
            shutil.move(str(path), str(target))
        except OSError as ex:
            raise FileHandlingException(f"Could not move '{path.name}' to {day_dir}: {ex}") from ex
        return target

    @staticmethod
    def _free_target(folder: Path, name: str) -> Path:
        """Never overwrite: a file delivered twice on the same day is kept as ``name_1.xml``, ``name_2.xml``, ..."""
        target = folder / name
        if not target.exists():
            return target
        stem, suffix = Path(name).stem, Path(name).suffix
        for counter in range(1, _MAX_NAME_SUFFIX):
            target = folder / f"{stem}_{counter}{suffix}"
            if not target.exists():
                return target
        raise FileHandlingException(f"Too many files named '{name}' in {folder}")
