"""Validate account-file shape without returning passwords or token fields."""
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

REF = re.compile(r'<[A-Z][A-Z0-9_]{0,79}_REF>')
LOGIN = re.compile(r'(?:@?[A-Za-z0-9_]{1,40}|<X_LOGIN>)')
EMAIL = re.compile(r'(?:[^\s<>@:/]+@[^\s<>@:/]+\.[^\s<>@:/]+|<[A-Z][A-Z0-9_]*EMAIL>)')


DELIVERY_HANDLE = re.compile(r'@?[A-Za-z0-9_]{1,15}')
HEX_LIKE = re.compile(r'[A-Fa-f0-9]{32,}')
BASE32_LIKE = re.compile(r'[A-Z2-7]{16,128}={0,6}', re.IGNORECASE)


CODE_LIKE = re.compile(r'[0-9]{6,8}')


def triple_delimiter_issue(row: str, number: int) -> dict:
    """Check six declared positions without exporting or authenticating credentials."""
    parts = row.split('---')
    result = {'line': number, 'format': 'DELIVERY_6_TRIPLE_DASH',
              'outer_fields': len(parts)}
    if len(parts) != 6:
        code = 'DELIVERY_FIELD_COUNT'
    else:
        login, password, email, auth_slot, login_slot, factor = parts
        if any(not part.strip() or part == '-' for part in parts):
            code = 'DELIVERY_EMPTY_FIELD'
        elif not DELIVERY_HANDLE.fullmatch(login) or not EMAIL.fullmatch(email):
            code = 'DELIVERY_IDENTITY_FORMAT'
        elif re.search(r'[\s\x00-\x1f\x7f]', auth_slot + login_slot):
            code = 'DELIVERY_TOKEN_FORMAT'
        elif CODE_LIKE.fullmatch(factor):
            result['factor_shape'] = 'NUMERIC_CODE_LIKE'
            code = 'DELIVERY_STRUCTURE_VALID_NOT_IMPORTED'
        elif BASE32_LIKE.fullmatch(factor):
            result['factor_shape'] = 'BASE32_LIKE'
            code = 'DELIVERY_STRUCTURE_VALID_NOT_IMPORTED'
        else:
            code = 'DELIVERY_FACTOR_FORMAT'
    return {'code': code, **result}


def delivery_issue(row: str, number: int) -> dict:
    """Classify vendor delimiters only; never return a field or accept a login."""
    parts = row.split('----')
    fourth = parts[3].split('|') if len(parts) >= 4 else []
    other_pipes = any('|' in part for i, part in enumerate(parts) if i != 3)
    name = None
    if not other_pipes:
        if (len(parts) == 7 and len(fourth) == 1
                and DELIVERY_HANDLE.fullmatch(parts[0]) and EMAIL.fullmatch(parts[2])
                and all(part.strip() and part.strip() != '-' for part in parts)
                and all(HEX_LIKE.fullmatch(part) for part in parts[4:6])
                and BASE32_LIKE.fullmatch(parts[6])):
            return {
                'line': number,
                'code': 'DELIVERY_LAYOUT_UNCONFIRMED',
                'outer_fields': 7,
                'fourth_pipe_fields': 1,
                'format': 'DELIVERY_7_OBSERVED',
            }
        if len(parts) == 9 and len(fourth) == 1:
            name = 'DELIVERY_9'
        elif len(parts) == 6 and len(fourth) == 3 and fourth[:2] == ['无密码', ''] and fourth[2]:
            name = 'DELIVERY_6_NO_MAIL_PASSWORD'
        elif len(parts) == 6 and len(fourth) == 4 and all(fourth):
            name = 'DELIVERY_6_MAIL_BUNDLE'
    return {
        'line': number,
        'code': 'DELIVERY_SHAPE_ONLY' if name else 'DELIVERY_SHAPE_UNKNOWN',
        'outer_fields': len(parts),
        'fourth_pipe_fields': len(fourth),
        'format': name,
    }


@dataclass(frozen=True, repr=False)
class DeliveryAccount:
    line: int
    login: str
    password: str
    email: str
    auth_token: str
    login_token: str
    factor: str

    @property
    def account_id(self) -> str:
        return hashlib.sha256(self.login.lstrip('@').casefold().encode()).hexdigest()[:16]

    def __repr__(self) -> str:
        return f'DeliveryAccount(line={self.line}, account_id={self.account_id!r})'


class AccountFileError(ValueError):
    def __init__(self, issues: list[dict]):
        super().__init__('ACCOUNT_FILE_INVALID')
        self.issues = issues


def load_delivery_accounts(path: Path) -> list[DeliveryAccount]:
    records, issues = load_delivery_accounts_partial(path)
    if issues or not records:
        if not records and not issues:
            issues.append({'line': 0, 'code': 'ACCOUNT_FILE_EMPTY'})
        raise AccountFileError(issues)
    return records


def load_delivery_accounts_partial(path: Path) -> tuple[list[DeliveryAccount], list[dict]]:
    """Load valid delivery rows while retaining redacted row-level issues."""
    records = []
    issues = []
    seen = set()
    for number, raw in enumerate(path.read_text(encoding='utf-8-sig').splitlines(), 1):
        row = raw.strip()
        if not row or row.startswith('#'):
            continue
        issue = triple_delimiter_issue(row, number)
        if issue['code'] != 'DELIVERY_STRUCTURE_VALID_NOT_IMPORTED':
            issues.append(issue)
            continue
        login, password, email, auth_token, login_token, factor = row.split('---')
        key = login.lstrip('@').casefold()
        if key in seen:
            issues.append({**issue, 'code': 'DUPLICATE_LOGIN'})
            continue
        seen.add(key)
        records.append(DeliveryAccount(number, login, password, email,
                                       auth_token, login_token, factor))
    if not records and not issues:
        issues.append({'line': 0, 'code': 'ACCOUNT_FILE_EMPTY'})
    return records, issues


def audit_accounts(path: Path, *, structure_only: bool = False) -> dict:
    issues = []
    records = []
    seen = set()
    accepted = 0
    for number, raw in enumerate(path.read_text(encoding='utf-8-sig').splitlines(), 1):
        row = raw.strip()
        if not row or row.startswith('#'):
            continue
        if '---' in row and '----' not in row:
            issue = triple_delimiter_issue(row, number)
            if structure_only and issue['code'] == 'DELIVERY_STRUCTURE_VALID_NOT_IMPORTED':
                key = row.split('---', 1)[0].lstrip('@').casefold()
                if key not in seen:
                    seen.add(key)
                    accepted += 1
                    records.append(issue)
                    continue
                issue = {**issue, 'code': 'DUPLICATE_LOGIN'}
            issues.append(issue)
            continue
        parts = row.split(':', 3)
        if '----' in row or len(parts) != 4 or len(parts[3].split('/')) != 6:
            issue = delivery_issue(row, number) if '----' in row else {'line': number, 'code': 'FIELD_COUNT'}
            issues.append(issue)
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
    report = {'accepted': accepted, 'rejected': len(issues), 'issues': issues}
    if structure_only:
        report.update(mode='structure_only', delivery_records=records)
    return report
