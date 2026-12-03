import unittest
from datetime import datetime, time, timedelta, timezone
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

from batch_processor.scheduling.daily_schedule import DailySchedule
from batch_processor.scheduling.scheduler import MAX_SLEEP_SECONDS, Scheduler


class FakeTime:
    """Clock and stop event in one: waiting advances the fake clock instead of sleeping."""

    def __init__(self, start: datetime, stop_after_waits: int = 100_000):
        self.now = start
        self.waits = []
        self._stopped = False
        self._remaining_waits = stop_after_waits

    def clock(self):
        return self.now

    # threading.Event interface used by the scheduler
    def is_set(self):
        return self._stopped

    def set(self):
        self._stopped = True

    def wait(self, seconds):
        self.waits.append(seconds)
        self.now += timedelta(seconds=seconds)
        self._remaining_waits -= 1
        if self._remaining_waits <= 0:
            self._stopped = True
        return self._stopped


UTC_SCHEDULE = DailySchedule([time(1, 0)], ZoneInfo("UTC"))


class SchedulerTest(unittest.TestCase):
    def test_task_runs_when_the_scheduled_time_is_reached(self):
        fake = FakeTime(datetime(2026, 12, 3, 0, 58, tzinfo=timezone.utc))
        runs = []

        def task():
            runs.append(fake.now)
            fake.set()  # stop after the first run

        Scheduler(UTC_SCHEDULE, task, fake.clock, fake).run_forever()

        self.assertEqual([datetime(2026, 12, 3, 1, 0, tzinfo=timezone.utc)], runs)
        self.assertEqual([MAX_SLEEP_SECONDS, MAX_SLEEP_SECONDS], fake.waits)

    def test_long_waits_are_split_so_the_clock_is_rechecked(self):
        fake = FakeTime(datetime(2026, 12, 3, 2, 0, tzinfo=timezone.utc), stop_after_waits=3)
        task = MagicMock()

        Scheduler(UTC_SCHEDULE, task, fake.clock, fake).run_forever()

        self.assertTrue(all(w <= MAX_SLEEP_SECONDS for w in fake.waits))
        task.assert_not_called()

    def test_run_immediately_runs_once_before_waiting(self):
        fake = FakeTime(datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc), stop_after_waits=1)
        task = MagicMock()

        Scheduler(UTC_SCHEDULE, task, fake.clock, fake).run_forever(run_immediately=True)

        task.assert_called_once()

    def test_runs_daily(self):
        fake = FakeTime(datetime(2026, 12, 3, 0, 0, tzinfo=timezone.utc))
        runs = []

        def task():
            runs.append(fake.now)
            if len(runs) == 3:
                fake.set()

        Scheduler(UTC_SCHEDULE, task, fake.clock, fake).run_forever()

        self.assertEqual([datetime(2026, 12, d, 1, 0, tzinfo=timezone.utc) for d in (3, 4, 5)], runs)

    def test_failing_task_does_not_stop_the_scheduler(self):
        fake = FakeTime(datetime(2026, 12, 3, 0, 59, tzinfo=timezone.utc))
        calls = []

        def task():
            calls.append(fake.now)
            if len(calls) == 2:
                fake.set()
            raise RuntimeError("bug")

        with self.assertLogs("batch_processor.scheduling.scheduler", level="ERROR") as logs:
            Scheduler(UTC_SCHEDULE, task, fake.clock, fake).run_forever()

        self.assertEqual(2, len(calls))
        self.assertTrue(any("keeps running" in l for l in logs.output))

    def test_stop_before_start_runs_nothing(self):
        fake = FakeTime(datetime(2026, 12, 3, 1, 0, tzinfo=timezone.utc))
        task = MagicMock()
        scheduler = Scheduler(UTC_SCHEDULE, task, fake.clock, fake)

        scheduler.stop()
        scheduler.run_forever(run_immediately=True)

        task.assert_not_called()

    def test_default_stop_event_ends_a_real_wait(self):
        scheduler = Scheduler(UTC_SCHEDULE, MagicMock())
        scheduler.stop()
        scheduler.run_forever()  # returns at once instead of waiting until 01:00


if __name__ == "__main__":
    unittest.main()
