"""Entry point: ``python -m batch_processor``.

By default the service keeps running and imports the access logs on the configured schedule
(``BATCH_SCHEDULE``, e.g. daily at 01:00). With ``BATCH_RUN_ONCE=true`` it imports once and exits,
e.g. for an external scheduler such as cron or a Kubernetes CronJob.

Exit codes: 0 = finished (rejected files are logged), 1 = database not usable (run-once mode),
2 = invalid configuration or folders.
"""

import logging
import signal
import sys
from datetime import datetime
from functools import partial

from batch_processor.config import ProcessedFileAction, Settings, load_settings
from batch_processor.exceptions import ConfigurationException, FileHandlingException
from batch_processor.files.file_archiver import FileArchiver
from batch_processor.import_runner import ImportRunner
from batch_processor.logging_config import configure_logging
from batch_processor.scheduling.daily_schedule import DailySchedule
from batch_processor.scheduling.scheduler import Scheduler

log = logging.getLogger("batch_processor")


def _check_folders(settings: Settings) -> None:
    if not settings.input_dir.is_dir():
        raise ConfigurationException(f"Input folder {settings.input_dir} does not exist")
    input_dir = settings.input_dir.resolve()
    targets = [settings.error_dir]
    if settings.processed_action is ProcessedFileAction.ARCHIVE:
        targets.append(settings.archive_dir)
    for target in filter(None, targets):
        # archiving "into" the input folder itself would make the next run pick the files up again
        if target.resolve() == input_dir:
            raise ConfigurationException(f"Archive/error folder {target} must differ from the input folder")


def _install_signal_handlers(scheduler: Scheduler) -> None:
    def handle_shutdown(signum, _frame):
        log.info("Received signal %s, shutting down", signal.Signals(signum).name)
        scheduler.stop()

    # docker stop sends SIGTERM, Ctrl+C sends SIGINT
    signal.signal(signal.SIGTERM, handle_shutdown)
    signal.signal(signal.SIGINT, handle_shutdown)


def main() -> int:
    configure_logging()
    try:
        settings = load_settings()
        configure_logging(settings.log_level)
        _check_folders(settings)
        archiver = FileArchiver(settings.processed_action, settings.archive_dir, settings.error_dir,
                                clock=partial(datetime.now, settings.timezone))
        archiver.prepare()
    except (ConfigurationException, FileHandlingException) as ex:
        log.critical("Invalid configuration: %s", ex)
        return 2

    log.info("Input folder %s, file patterns %s, processed files: %s",
             settings.input_dir, list(settings.file_patterns), settings.processed_action.value)
    run_import = ImportRunner(settings, archiver)

    if settings.run_once:
        return 0 if run_import() is not None else 1

    scheduler = Scheduler(DailySchedule(settings.schedule_times, settings.timezone), run_import)
    _install_signal_handlers(scheduler)
    scheduler.run_forever(run_immediately=settings.run_on_startup)
    return 0


if __name__ == "__main__":
    sys.exit(main())
