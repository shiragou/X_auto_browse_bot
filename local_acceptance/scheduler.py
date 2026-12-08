"""Local scheduling decisions. Calendar day 1 is the first successful login."""
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Plan:
    window: str
    minutes: tuple[int, int]
    sections: bool = True
    searches: int = 0
    follow: bool = False


def phase(day: int, search_branch: bool = True) -> Plan:
    if day < 1:
        raise ValueError('INVALID_DAY')
    if day <= 3:
        return Plan('evening', (10, 15))
    if day <= 7:
        return Plan('evening', (10, 15), follow=True)
    if day <= 14:
        return Plan('morning_or_afternoon', (5, 10), searches=int(search_branch))
    return Plan('daily', (15, 30), searches=3, follow=True)


def account_day(first_success: date, today: date) -> int:
    return max(1, (today - first_success).days + 1)


def weekly_due(last_success: date | None, today: date) -> bool:
    return last_success is None or last_success.isocalendar()[:2] != today.isocalendar()[:2]
