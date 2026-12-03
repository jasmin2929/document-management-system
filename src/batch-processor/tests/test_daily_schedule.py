import unittest
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

from batch_processor.scheduling.daily_schedule import DailySchedule

VIENNA = ZoneInfo("Europe/Vienna")


def vienna(*args):
    return datetime(*args, tzinfo=VIENNA)


class DailyScheduleTest(unittest.TestCase):
    def test_later_today_when_the_time_has_not_passed_yet(self):
        schedule = DailySchedule([time(1, 0)], VIENNA)
        self.assertEqual(vienna(2026, 12, 3, 1, 0), schedule.next_run(vienna(2026, 12, 3, 0, 30)))

    def test_tomorrow_when_the_time_has_passed(self):
        schedule = DailySchedule([time(1, 0)], VIENNA)
        self.assertEqual(vienna(2026, 12, 4, 1, 0), schedule.next_run(vienna(2026, 12, 3, 10, 0)))

    def test_exactly_at_the_run_time_returns_the_next_day(self):
        # "strictly after": the run that just finished at 01:00 must not be started again
        schedule = DailySchedule([time(1, 0)], VIENNA)
        self.assertEqual(vienna(2026, 12, 4, 1, 0), schedule.next_run(vienna(2026, 12, 3, 1, 0)))

    def test_several_times_per_day(self):
        schedule = DailySchedule([time(13, 30), time(1, 0)], VIENNA)
        self.assertEqual(vienna(2026, 12, 3, 13, 30), schedule.next_run(vienna(2026, 12, 3, 2, 0)))
        self.assertEqual(vienna(2026, 12, 4, 1, 0), schedule.next_run(vienna(2026, 12, 3, 14, 0)))

    def test_input_in_utc_is_converted_to_the_schedule_time_zone(self):
        schedule = DailySchedule([time(1, 0)], VIENNA)
        # 23:30 UTC on 3 Dec is already 00:30 on 4 Dec in Vienna (UTC+1)
        now = datetime(2026, 12, 3, 23, 30, tzinfo=timezone.utc)
        next_run = schedule.next_run(now)
        self.assertEqual(vienna(2026, 12, 4, 1, 0), next_run)
        self.assertEqual(datetime(2026, 12, 4, 0, 0, tzinfo=timezone.utc), next_run.astimezone(timezone.utc))

    def test_summer_time_offset_is_respected(self):
        schedule = DailySchedule([time(1, 0)], VIENNA)
        next_run = schedule.next_run(vienna(2026, 7, 1, 12, 0))
        # 01:00 in Vienna summer time (UTC+2) is 23:00 UTC of the previous day
        self.assertEqual(datetime(2026, 7, 1, 23, 0, tzinfo=timezone.utc), next_run.astimezone(timezone.utc))

    def test_time_that_does_not_exist_on_the_spring_forward_day_is_shifted(self):
        # on 29 March 2026 clocks jump from 02:00 to 03:00 in Vienna
        schedule = DailySchedule([time(2, 30)], VIENNA)
        next_run = schedule.next_run(vienna(2026, 3, 29, 0, 0))
        self.assertEqual(datetime(2026, 3, 29, 1, 30, tzinfo=timezone.utc), next_run.astimezone(timezone.utc))

    def test_time_that_exists_twice_in_autumn_runs_only_once(self):
        # on 25 October 2026 clocks go back from 03:00 to 02:00 in Vienna, so 02:30 happens twice
        schedule = DailySchedule([time(2, 30)], VIENNA)
        first = schedule.next_run(vienna(2026, 10, 25, 0, 0))
        second = schedule.next_run(first)
        self.assertEqual(datetime(2026, 10, 25, 0, 30, tzinfo=timezone.utc), first.astimezone(timezone.utc))
        self.assertEqual(vienna(2026, 10, 26, 2, 30), second)

    def test_naive_datetime_is_refused(self):
        with self.assertRaises(ValueError):
            DailySchedule([time(1, 0)], VIENNA).next_run(datetime(2026, 12, 3))

    def test_empty_schedule_is_refused(self):
        with self.assertRaises(ValueError):
            DailySchedule([], VIENNA)

    def test_describe(self):
        self.assertEqual("daily at 01:00, 13:30 (Europe/Vienna)",
                         DailySchedule([time(13, 30), time(1, 0)], VIENNA).describe())


if __name__ == "__main__":
    unittest.main()
