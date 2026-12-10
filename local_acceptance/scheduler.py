"""Local scheduling decisions. Calendar day 1 is the first successful login."""
import hashlib
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Plan:
    window: str
    minutes: tuple[int, int]
    sections: bool = True
    searches: int = 0
    follow: bool = False


def phase(day: int, search_branch: bool = True, account_id: str | None = None) -> Plan:
    if day < 1:
        raise ValueError('INVALID_DAY')
    if day <= 3:
        return Plan('evening', (10, 15))
    if day <= 7:
        return Plan('evening', (10, 15), follow=True)
    if day <= 14:
        return Plan('morning_or_afternoon', (5, 10), searches=int(search_branch))
    if account_id is None:
        return Plan('daily', (10, 15), searches=3, follow=True)
    seed = hashlib.sha256(f'{account_id}:{day}'.encode()).digest()
    return Plan('daily', (10, 15), searches=1 + seed[0] % 3,
                follow=bool(seed[1] % 2))


def target_seconds(plan: Plan, account_id: str | None, day: int,
                   slot: str = 'daily') -> int:
    """Sample one deterministic target from the plan's minute contract."""
    seed = hashlib.sha256(
        f'{account_id or "fixture"}:{day}:{slot}'.encode()).digest()
    low, high = plan.minutes
    return low * 60 + int.from_bytes(seed[:2], 'big') % ((high - low) * 60 + 1)


def account_day(first_success: date, today: date) -> int:
    return max(1, (today - first_success).days + 1)


def weekly_due(last_success: date | None, today: date) -> bool:
    """Backward-compatible weekly helper used by older callers."""
    return last_success is None or last_success.isocalendar()[:2] != today.isocalendar()[:2]


def slot_for(day: int, hour: int) -> str:
    if day <= 7:
        return 'evening'
    if day <= 14:
        return 'morning' if hour < 12 else 'afternoon'
    return 'daily'
