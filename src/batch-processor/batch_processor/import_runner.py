import logging
from typing import Callable, Optional

import psycopg

from batch_processor.batch_job import BatchJob, BatchResult
from batch_processor.config import Settings
from batch_processor.exceptions import PersistenceException
from batch_processor.files.file_archiver import FileArchiver
from batch_processor.parsing.access_log_parser import AccessLogParser
from batch_processor.persistence import database
from batch_processor.persistence.access_log_repository import AccessLogRepository

log = logging.getLogger(__name__)


class ImportRunner:
    """One complete import: connect, make sure the table exists, import all files, disconnect.

    A new connection is opened for every run instead of keeping one open between the daily runs:
    an idle connection can be closed by the database or the network during the day, and a fresh one
    also picks up a restarted PostgreSQL without any special handling.
    """

    def __init__(
        self,
        settings: Settings,
        archiver: FileArchiver,
        parser: Optional[AccessLogParser] = None,
        connect: Callable[[Settings], psycopg.Connection] = database.connect,
    ) -> None:
        self._settings = settings
        self._archiver = archiver
        # the XSD is compiled once and reused for every run
        self._parser = parser or AccessLogParser(settings.max_file_bytes)
        self._connect = connect

    def __call__(self) -> Optional[BatchResult]:
        """Run the import. Returns None if the database could not be used, so nothing was imported."""
        try:
            connection = self._connect(self._settings)
        except PersistenceException as ex:
            log.critical("%s", ex)
            return None

        with connection:
            try:
                repository = AccessLogRepository(connection)
                repository.ensure_schema()
                job = BatchJob(self._settings.input_dir, self._parser, repository,
                               self._settings.file_patterns, self._archiver)
                return job.run()
            except PersistenceException as ex:
                log.critical("%s", ex)
                return None
