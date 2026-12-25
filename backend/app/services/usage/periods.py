"""Calendar periods in UTC for usage reports and the retention of the ledger."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Final, Literal

Period = Literal["day", "week", "month"]
#: Periods in one report, the current one included.
SPAN: Final[dict[Period, int]] = {"day": 30, "week": 12, "month": 12}
_MONTHS: Final = 12


def months_before(moment: datetime, months: int) -> datetime:
    """The first moment of the month that lies `months` before."""
    index = moment.year * _MONTHS + moment.month - 1 - months
    start = moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return start.replace(year=index // _MONTHS, month=index % _MONTHS + 1)


def period_start(moment: datetime, period: Period) -> datetime:
    """Start of the day, the week (Monday) or the month; like date_trunc of PostgreSQL."""
    day = moment.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "week":
        return day - timedelta(days=day.weekday())
    return day if period == "day" else day.replace(day=1)


def report_start(now: datetime, period: Period) -> datetime:
    """Start of the oldest period of a report."""
    first, back = period_start(now, period), SPAN[period] - 1
    if period == "month":
        return months_before(first, back)
    return first - timedelta(days=back * (7 if period == "week" else 1))
