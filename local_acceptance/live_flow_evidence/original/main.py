"""Local acceptance CLI. There is no live-site or credential-loading mode."""
import argparse
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import Error as BrowserError

from accounts_config import audit_accounts
from auth_fixture import validate_session
from browser_executor import SCENARIOS, open_fixture
from page_tasks import run_tasks
from persistence import state_db, transition
from scheduler import phase

ROOT = Path(__file__).resolve().parent


def run_demo(work, day, scenario, channel):
    work.mkdir(parents=True, exist_ok=True)
    plan = phase(day)
    run_key = 'fixture_account'
    trace = []
    results = []
    with state_db(work / 'state.sqlite') as db:
        def record(state):
            transition(db, run_key, state)
            trace.append(state)
        record('INITIALIZE')
        record('BROWSER_START')
        try:
            with open_fixture(work, scenario, channel) as page:
                status = validate_session(page, record, scenario)
                if status == 'READY':
                    status, results = run_tasks(page, plan, record, db,
                                                f'{run_key}:{day}:follow', scenario)
            if status == 'COMPLETE':
                record('SETTLE')
                record('SLEEP')
        except (BrowserError, sqlite3.Error, RuntimeError) as error:
            record('EXCEPTION_RECORDED')
            return {'status': 'ERROR', 'error': type(error).__name__, 'trace': trace}
    return {'status': status, 'trace': trace, 'visible_search_results': results}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    audit = commands.add_parser('audit')
    audit.add_argument('account_file', type=Path)
    audit.add_argument('--structure-only', action='store_true',
                       help='count valid six-slot delivery rows without importing credentials')
    demo = commands.add_parser('demo')
    demo.add_argument('--day', type=int, default=15, choices=range(1, 366), metavar='1..365')
    demo.add_argument('--scenario', choices=sorted(SCENARIOS), default='normal')
    demo.add_argument('--channel', choices=('chrome', 'chromium'), default='chrome')
    args = parser.parse_args(argv)
    try:
        if args.command == 'audit':
            report = audit_accounts(args.account_file, structure_only=args.structure_only)
            code = 2 if report['rejected'] else 0
        else:
            with tempfile.TemporaryDirectory(prefix='fixture-run-', dir=ROOT) as directory:
                report = run_demo(Path(directory), args.day, args.scenario, args.channel)
            code = {
                'COMPLETE': 0, 'PAUSED_REVIEW': 3, 'PENDING_RECONCILIATION': 4,
                'LOGIN_FORM_INVALID': 5, 'LOGIN_REJECTED': 6, 'LOGIN_RETRYABLE': 7,
            }.get(report['status'], 1)
    except (OSError, UnicodeError, sqlite3.Error) as error:
        print(type(error).__name__, file=sys.stderr)
        return 1
    print(json.dumps(report, sort_keys=True))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
