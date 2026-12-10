"""Deterministic, no-wait verification of the 15-day account schedule."""
from __future__ import annotations

import hashlib
from datetime import date, timedelta
from pathlib import Path

from accounts_config import DeliveryAccount, load_delivery_accounts_partial
from scheduler import phase


def _byte(account_id: str, day: int, slot: str, offset: int = 0) -> int:
    seed = hashlib.sha256(f'{account_id}:{day}:{slot}'.encode()).digest()
    return seed[offset % len(seed)]


def _duration(account_id: str, day: int, slot: str, minutes: tuple[int, int]) -> int:
    low, high = minutes
    return low + _byte(account_id, day, slot, 2) % (high - low + 1)


def simulate_account(account: DeliveryAccount, start: date,
                     days: int = 15) -> dict:
    if days < 1:
        raise ValueError('INVALID_SIMULATION_DAYS')
    sessions = []
    for day in range(1, days + 1):
        current = start + timedelta(days=day - 1)
        slots = ('evening',) if day <= 7 else (
            ('morning', 'afternoon') if day <= 14 else ('daily',))
        for slot in slots:
            plan = phase(day, account_id=account.account_id)
            duration = _duration(account.account_id, day, slot, plan.minutes)
            searches = plan.searches
            follows = int(plan.follow)
            sessions.append({
                'date': current.isoformat(), 'day': day, 'slot': slot,
                'duration_minutes': duration,
                'duration_range': list(plan.minutes),
                'sections_browsed': 2 if plan.sections else 1,
                'searches': searches, 'follows': follows,
                'actions': (['browse'] + ['search'] * searches
                            + ['follow'] * follows),
            })
    verify_sessions(sessions)
    return {'account_id': account.account_id, 'sessions': sessions,
            'session_count': len(sessions),
            'total_searches': sum(item['searches'] for item in sessions),
            'total_follows': sum(item['follows'] for item in sessions)}


def verify_sessions(sessions: list[dict]) -> None:
    """Assert every simulated session obeys its phase contract."""
    if not sessions:
        raise AssertionError('NO_SIMULATED_SESSIONS')
    for item in sessions:
        day = item['day']
        low, high = item['duration_range']
        if not low <= item['duration_minutes'] <= high:
            raise AssertionError(f'DURATION_OUT_OF_RANGE_DAY_{day}')
        if item['sections_browsed'] < 2:
            raise AssertionError(f'SECTION_COUNT_DAY_{day}')
        expected_slots = ('evening',) if day <= 7 else (
            ('morning', 'afternoon') if day <= 14 else ('daily',))
        if item['slot'] not in expected_slots:
            raise AssertionError(f'SLOT_MISMATCH_DAY_{day}')
        if day <= 3 and (item['searches'] or item['follows']):
            raise AssertionError(f'EARLY_ACTION_MISMATCH_DAY_{day}')
        if 4 <= day <= 7 and (item['searches'] or item['follows'] != 1):
            raise AssertionError(f'FOLLOW_ACTION_MISMATCH_DAY_{day}')
        if 8 <= day <= 14 and item['searches'] not in (0, 1):
            raise AssertionError(f'MID_SEARCH_MISMATCH_DAY_{day}')
        if day >= 15 and not 1 <= item['searches'] <= 3:
            raise AssertionError(f'DAILY_SEARCH_MISMATCH_DAY_{day}')
        if day >= 15 and item['follows'] not in (0, 1):
            raise AssertionError(f'DAILY_FOLLOW_MISMATCH_DAY_{day}')


def simulate_accounts_file(path: Path, start: date,
                           days: int = 15) -> dict:
    accounts, issues = load_delivery_accounts_partial(path)
    results = [simulate_account(account, start, days) for account in accounts]
    return {
        'status': 'SIMULATION_COMPLETE' if results else 'SIMULATION_EMPTY',
        'days': days, 'accounts': len(accounts),
        'invalid_rows': issues, 'results': results,
    }
