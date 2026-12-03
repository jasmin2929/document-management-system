from datetime import date, datetime, time, timedelta, timezone
from typing import Sequence
from zoneinfo import ZoneInfo


class DailySchedule:
    """Fixed run times every day, interpreted in a configurable time zone (e.g. 01:00 Europe/Vienna).

    A time zone is needed because "01:00" means the operator's local time, while containers run in UTC.
    All comparisons are done in UTC: Python compares and subtracts two datetimes that share the same
    tzinfo by their wall-clock values only, which would be off by one hour around daylight-saving changes.
    """

    def __init__(self, times: Sequence[time], tz: ZoneInfo) -> None:
        if not times:
            raise ValueError("At least one run time is required")
        self._times = tuple(sorted(times))
        self._tz = tz

    @property
    def times(self) -> Sequence[time]:
        return self._times

    @property
    def timezone(self) -> ZoneInfo:
        return self._tz

    def next_run(self, after: datetime) -> datetime:
        """Return the first run time strictly after ``after`` (an aware datetime), in the schedule's time zone."""
        if after.tzinfo is None:
            raise ValueError("'after' must be timezone-aware")
        after_utc = after.astimezone(timezone.utc)
        today = after.astimezone(self._tz).date()

        # today and tomorrow are always enough; the extra day covers the shifts of a DST change
        for offset in range(3):
            day = today + timedelta(days=offset)
            for run_time in self._times:
                candidate = self._localize(day, run_time)
                if candidate.astimezone(timezone.utc) > after_utc:
                    return candidate
        raise AssertionError("unreachable: a daily schedule always has a run within three days")

    def _localize(self, day: date, run_time: time) -> datetime:
        local = datetime.combine(day, run_time, tzinfo=self._tz)
        # Round trip through UTC normalizes times that do not exist locally: on the spring-forward day
        # 02:30 does not exist in Europe/Vienna and becomes 03:30. A time that exists twice (autumn)
        # resolves to its first occurrence (fold=0), so the job still runs only once.
        return local.astimezone(timezone.utc).astimezone(self._tz)

    def describe(self) -> str:
        return f"daily at {', '.join(t.strftime('%H:%M') for t in self._times)} ({self._tz.key})"
