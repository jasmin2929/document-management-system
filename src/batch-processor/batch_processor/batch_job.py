import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import List

from batch_processor.exceptions import InvalidAccessLogException, PersistenceException
from batch_processor.logging_config import sanitize
from batch_processor.parsing.access_log_parser import AccessLogParser
from batch_processor.persistence.access_log_repository import AccessLogRepository

log = logging.getLogger(__name__)

# TODO sprint 6 (second half of task 2): make the pattern configurable
FILE_PATTERN = "*.xml"


@dataclass
class BatchResult:
    """Outcome of one run. processed_files are the ones that can be archived/removed afterwards."""

    processed_files: List[Path] = field(default_factory=list)
    failed_files: List[Path] = field(default_factory=list)
    entries_stored: int = 0


class BatchJob:
    """Imports every access-log file in the input folder into the database.

    A broken file is logged and skipped, the other files are still imported.
    """

    def __init__(self, input_dir: Path, parser: AccessLogParser, repository: AccessLogRepository) -> None:
        self._input_dir = input_dir
        self._parser = parser
        self._repository = repository

    def run(self) -> BatchResult:
        files = self._find_files()
        log.info("Batch run started: %d file(s) matching '%s' in %s", len(files), FILE_PATTERN, self._input_dir)

        result = BatchResult()
        for path in files:
            if self._import_file(path, result):
                result.processed_files.append(path)
            else:
                result.failed_files.append(path)

        log.info("Batch run finished: %d file(s) imported, %d failed, %d entries stored",
                 len(result.processed_files), len(result.failed_files), result.entries_stored)
        return result

    def _find_files(self) -> List[Path]:
        files = []
        for path in sorted(self._input_dir.glob(FILE_PATTERN)):
            # a symlink could point outside the input folder, e.g. to a secret on the host
            if path.is_symlink() or not path.is_file():
                log.warning("Skipped '%s': not a regular file", sanitize(path.name))
                continue
            files.append(path)
        return files

    def _import_file(self, path: Path, result: BatchResult) -> bool:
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
            return False
        except PersistenceException as ex:
            log.error("Could not store '%s': %s", name, sanitize(ex, 500))
            return False
        except OSError as ex:
            log.error("Could not read '%s': %s", name, sanitize(ex))
            return False

        result.entries_stored += stored
        log.info("Imported '%s': %d entries from '%s' for %s",
                 name, stored, access_log.source_system, access_log.access_date.isoformat())
        return True
