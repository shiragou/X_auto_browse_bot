"""Validate account-file shape without returning passwords or token fields."""
import re
from pathlib import Path

REF = re.compile(r'<[A-Z][A-Z0-9_]{0,79}_REF>')
LOGIN = re.compile(r'(?:@?[A-Za-z0-9_]{1,40}|<X_LOGIN>)')
EMAIL = re.compile(r'(?:[^\s<>@:/]+@[^\s<>@:/]+\.[^\s<>@:/]+|<[A-Z][A-Z0-9_]*EMAIL>)')


def audit_accounts(path: Path) -> dict:
    issues = []
    seen = set()
    accepted = 0
    for number, raw in enumerate(path.read_text(encoding='utf-8-sig').splitlines(), 1):
        row = raw.strip()
        if not row or row.startswith('#'):
            continue
        parts = row.split(':', 3)
        if len(parts) != 4 or len(parts[3].split('/')) != 6:
            issues.append({'line': number, 'code': 'FIELD_COUNT'})
            continue
        login, password, email, tail = parts
        key = login.lstrip('@').casefold()
        if not LOGIN.fullmatch(login) or (email != '-' and not EMAIL.fullmatch(email)):
            code = 'IDENTITY_FORMAT'
        elif any(value != '-' and not REF.fullmatch(value)
                 for value in (password, *tail.split('/'))):
            code = 'SECRET_REFERENCE_REQUIRED'
        elif key in seen:
            code = 'DUPLICATE_LOGIN'
        else:
            accepted += 1
            seen.add(key)
            continue
        issues.append({'line': number, 'code': code})
    return {'accepted': accepted, 'rejected': len(issues), 'issues': issues}
