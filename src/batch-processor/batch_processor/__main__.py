"""Entry point: ``python -m batch_processor`` imports all access logs in the input folder once.

Exit codes: 0 = run finished (failed files are logged), 1 = database not reachable, 2 = invalid configuration.
"""

import logging
import sys

from batch_processor.batch_job import BatchJob
from batch_processor.config import load_settings
from batch_processor.exceptions import ConfigurationException, PersistenceException
from batch_processor.logging_config import configure_logging
from batch_processor.parsing.access_log_parser import AccessLogParser
from batch_processor.persistence import database
from batch_processor.persistence.access_log_repository import AccessLogRepository

log = logging.getLogger("batch_processor")


def main() -> int:
    configure_logging()
    try:
        settings = load_settings()
    except ConfigurationException as ex:
        log.critical("Invalid configuration: %s", ex)
        return 2
    configure_logging(settings.log_level)

    if not settings.input_dir.is_dir():
        log.critical("Input folder %s does not exist", settings.input_dir)
        return 2

    try:
        connection = database.connect(settings)
    except PersistenceException as ex:
        log.critical("%s", ex)
        return 1

    # TODO sprint 6 (second half of task 2): run this on a configurable schedule (e.g. daily at 01:00)
    #  and archive/remove result.processed_files afterwards
    with connection:
        try:
            repository = AccessLogRepository(connection)
            repository.ensure_schema()
            BatchJob(settings.input_dir, AccessLogParser(settings.max_file_bytes), repository).run()
        except PersistenceException as ex:
            log.critical("%s", ex)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
