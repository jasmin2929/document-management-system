import logging
import threading
from datetime import datetime, timezone
from typing import Callable, Optional

from batch_processor.scheduling.daily_schedule import DailySchedule

log = logging.getLogger(__name__)

# Upper bound for one sleep: the clock is re-checked at least this often, so a changed system time
# or a host that was suspended does not delay a run by hours.
MAX_SLEEP_SECONDS = 60.0


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Scheduler:
    """Runs a task at the times of a :class:`DailySchedule` until :meth:`stop` is called.

    Runs never overlap: the task runs in the scheduler's own thread, and the next run time is computed
    after the task has finished. A run that takes longer than the gap to the next time therefore skips
    that time instead of starting a second import in parallel.
    """

    def __init__(
        self,
        schedule: DailySchedule,
        task: Callable[[], object],
        clock: Callable[[], datetime] = utc_now,
        stop_event: Optional[threading.Event] = None,
    ) -> None:
        self._schedule = schedule
        self._task = task
        self._clock = clock
        self._stop_event = stop_event or threading.Event()

    def stop(self) -> None:
        """Ask the scheduler to stop. A run in progress is finished first; waiting ends immediately."""
        self._stop_event.set()

    def run_forever(self, run_immediately: bool = False) -> None:
        log.info("Scheduler started: %s", self._schedule.describe())
        if run_immediately and not self._stop_event.is_set():
            log.info("Running the import once on startup")
            self._run_task()

        next_run = self._next_run()
        while not self._stop_event.is_set():
            remaining = (next_run.astimezone(timezone.utc) - self._clock()).total_seconds()
            if remaining > 0:
                # Event.wait instead of time.sleep: a SIGTERM (docker stop) ends the wait at once
                self._stop_event.wait(min(remaining, MAX_SLEEP_SECONDS))
                continue
            self._run_task()
            next_run = self._next_run()
        log.info("Scheduler stopped")

    def _next_run(self) -> datetime:
        next_run = self._schedule.next_run(self._clock())
        log.info("Next import scheduled for %s", next_run.isoformat())
        return next_run

    def _run_task(self) -> None:
        try:
            self._task()
        except Exception:  # noqa: BLE001 - one failed run must not stop the daily service
            log.exception("Scheduled import failed unexpectedly; the scheduler keeps running")
