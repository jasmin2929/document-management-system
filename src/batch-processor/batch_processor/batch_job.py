import logging
from dataclasses import dataclass, field
from enum import Enum
from fnmatch import fnmatchcase
from pathlib import Path
from typing import List, Optional, Sequence

from batch_processor.exceptions import FileHandlingException, InvalidAccessLogException, PersistenceException
from batch_processor.files.file_archiver import FileArchiver
from batch_processor.logging_config import sanitize
from batch_processor.parsing.access_log_parser import AccessLogParser
from batch_processor.persistence.access_log_repository import AccessLogRepository

log = logging.getLogger(__name__)

DEFAULT_FILE_PATTERNS = ("*.xml",)


class _Outcome(Enum):
    IMPORTED = "imported"
    REJECTED = "rejected"  # the content is invalid: retrying the same file will never succeed
    FAILED = "failed"      # temporary problem (database, file system): the file is retried on the next run


@dataclass
class BatchResult:
    """Outcome of one run."""

    processed_files: List[Path] = field(default_factory=list)
    rejected_files: List[Path] = field(default_factory=list)
    failed_files: List[Path] = field(default_factory=list)
    # imported, but could not be archived/removed: they are imported again (idempotently) on the next run
    unarchived_files: List[Path] = field(default_factory=list)
    entries_stored: int = 0


class BatchJob:
    """Imports every access-log file in the input folder whose name matches one of the configured patterns.

    Each file is handled on its own: a broken file is logged and set aside, the other files are still imported.
    """

    def __init__(
        self,
        input_dir: Path,
        parser: AccessLogParser,
        repository: AccessLogRepository,
        file_patterns: Sequence[str] = DEFAULT_FILE_PATTERNS,
        archiver: Optional[FileArchiver] = None,
    ) -> None:
        self._input_dir = input_dir
        self._parser = parser
        self._repository = repository
        self._file_patterns = tuple(file_patterns)
        self._archiver = archiver

    def run(self) -> BatchResult:
        files = self._find_files()
        log.info("Batch run started: %d file(s) matching %s in %s",
                 len(files), ", ".join(f"'{p}'" for p in self._file_patterns), self._input_dir)

        result = BatchResult()
        for path in files:
            outcome, reason = self._import_file(path, result)
            if outcome is _Outcome.IMPORTED:
                result.processed_files.append(path)
                self._after_import(path, result)
            elif outcome is _Outcome.REJECTED:
                result.rejected_files.append(path)
                self._after_reject(path, reason)
            else:
                result.failed_files.append(path)

        log.info("Batch run finished: %d file(s) imported, %d rejected, %d failed, %d entries stored",
                 len(result.processed_files), len(result.rejected_files), len(result.failed_files),
                 result.entries_stored)
        if result.unarchived_files:
            log.warning("%d imported file(s) could not be archived/removed and will be imported again next run",
                        len(result.unarchived_files))
        return result

    def _matches(self, name: str) -> bool:
        # case-sensitive on every OS, so a pattern behaves the same on a Windows dev machine and in the container
        return any(fnmatchcase(name, pattern) for pattern in self._file_patterns)

    def _find_files(self) -> List[Path]:
        files = []
        # iterdir (not glob/rglob): only the top level of the input folder is read, archive or error
        # subfolders inside it are never picked up again
        for path in sorted(self._input_dir.iterdir()):
            if not self._matches(path.name):
                continue
            # a symlink could point outside the input folder, e.g. to a secret on the host
            if path.is_symlink() or not path.is_file():
                log.warning("Skipped '%s': not a regular file", sanitize(path.name))
                continue
            files.append(path)
        return files

    def _import_file(self, path: Path, result: BatchResult) -> tuple[_Outcome, str]:
        name = sanitize(path.name)
        try:
            access_log = self._parser.parse(path.read_bytes())
            unknown = self._repository.unknown_document_ids(e.document_id for e in access_log.entries)
            if unknown:
                # still stored: the external system may know documents that were deleted in the DMS meanwhile
                log.warning("'%s' references %d document ID(s) unknown to the DMS: %s",
                            name, len(unknown), sorted(unknown)[:10])
            stored = self._repository.save(access_log, path.name)
        except InvalidAccessLogException as ex:
            log.error("Rejected '%s': %s", name, sanitize(ex, 500))
            return _Outcome.REJECTED, str(ex)
        except PersistenceException as ex:
            log.error("Could not store '%s': %s", name, sanitize(ex, 500))
            return _Outcome.FAILED, str(ex)
        except OSError as ex:
            log.error("Could not read '%s': %s", name, sanitize(ex))
            return _Outcome.FAILED, str(ex)

        result.entries_stored += stored
        log.info("Imported '%s': %d entries from '%s' for %s",
                 name, stored, access_log.source_system, access_log.access_date.isoformat())
        return _Outcome.IMPORTED, ""

    def _after_import(self, path: Path, result: BatchResult) -> None:
        if self._archiver is None:
            return
        try:
            self._archiver.handle_processed(path)
        except FileHandlingException as ex:
            # the data is already committed; the file stays and the upsert makes a re-import harmless
            log.error("Imported '%s' but could not archive/remove it: %s", sanitize(path.name), sanitize(ex, 500))
            result.unarchived_files.append(path)

    def _after_reject(self, path: Path, reason: str) -> None:
        if self._archiver is None:
            return
        try:
            self._archiver.handle_rejected(path, reason)
        except FileHandlingException as ex:
            log.error("Could not move rejected file '%s': %s", sanitize(path.name), sanitize(ex, 500))
