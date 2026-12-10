"""Local fixture checks plus an explicit persistent-profile live browser entry."""
import argparse
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

from DrissionPage.errors import BaseError as BrowserError

from accounts_config import AccountFileError, audit_accounts
from auth_fixture import validate_session
from browser_executor import SCENARIOS, open_fixture
from page_tasks import run_tasks
from persistence import state_db, transition
from scheduler import phase
from schedule_simulation import simulate_accounts_file
from live_browser import run_live, run_live_all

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
    live = commands.add_parser('live')
    live.add_argument('account_file', type=Path)
    live.add_argument('--work-dir', type=Path, default=ROOT / 'live-runtime')
    selection = live.add_mutually_exclusive_group()
    selection.add_argument('--account-index', type=int, default=0)
    selection.add_argument('--all', action='store_true')
    live.add_argument('--channel', choices=('chrome', 'chromium'), default='chrome')
    live.add_argument('--proxy')
    live.add_argument('--browse-cycles', type=int, default=2)
    live.add_argument('--browse-seconds', type=int,
                      help='test override; omit to use the phase target')
    live.add_argument('--inter-account-delay', type=int, default=30)
    simulation = commands.add_parser('simulate')
    simulation.add_argument('account_file', type=Path)
    simulation.add_argument('--start-date', default='2026-12-10')
    simulation.add_argument('--days', type=int, default=15, choices=range(1, 366))
    args = parser.parse_args(argv)
    try:
        if args.command == 'audit':
            report = audit_accounts(args.account_file, structure_only=args.structure_only)
            code = 2 if report['rejected'] else 0
        elif args.command == 'demo':
            with tempfile.TemporaryDirectory(prefix='fixture-run-', dir=ROOT) as directory:
                report = run_demo(Path(directory), args.day, args.scenario, args.channel)
            code = {
                'COMPLETE': 0, 'PAUSED_REVIEW': 3, 'PENDING_RECONCILIATION': 4,
                'LOGIN_FORM_INVALID': 5, 'LOGIN_REJECTED': 6, 'LOGIN_RETRYABLE': 7,
            }.get(report['status'], 1)
        elif args.command == 'simulate':
            start = __import__('datetime').date.fromisoformat(args.start_date)
            report = simulate_accounts_file(args.account_file, start, args.days)
            code = 0 if report['status'] == 'SIMULATION_COMPLETE' and not report['invalid_rows'] else 2
        else:
            if args.all:
                report = run_live_all(args.account_file, args.work_dir,
                                      args.channel, args.proxy, args.browse_cycles,
                                      args.inter_account_delay,
                                      args.browse_seconds)
                code = (20 if report['failed'] else
                        2 if report.get('account_invalid') else
                        10 if report['cooldown'] or report['batch_cooldown'] else
                        19 if report['not_due'] else 0)
            else:
                report = run_live(args.account_file, args.work_dir, args.account_index,
                                  args.channel, args.proxy, args.browse_cycles,
                                  browse_seconds=args.browse_seconds)
                code = {
                    'AUTOMATIC_BROWSING': 0, 'LOGIN_COOLDOWN': 10,
                    'BATCH_COOLDOWN': 10,
                    'LOGIN_THROTTLED': 11, 'LOGIN_PASSWORD_REJECTED': 12,
                    'LOGIN_KNOWLEDGE_CHECK_REJECTED': 13,
                    'TWO_FACTOR_REJECTED': 14, 'LOGIN_SAFETY_CHALLENGE': 16,
                    'LOGIN_ACCESS_DENIED': 15, 'BROWSER_ERROR': 15,
                    'LOGIN_FORM_INVALID': 18, 'LOGIN_ENTRY_NOT_FOUND': 18,
                    'BROWSE_NOT_DUE': 19, 'BROWSE_ERROR': 17,
                    'BROWSE_TOO_SHORT': 17,
                }.get(report['status'], 1)
    except AccountFileError as error:
        report = {'status': 'ACCOUNT_FILE_INVALID', 'issues': error.issues}
        code = 2
    except (OSError, UnicodeError, sqlite3.Error) as error:
        report = {'status': 'ACCOUNT_FILE_UNREADABLE',
                  'error_code': type(error).__name__}
        code = 2
    print(json.dumps(report, sort_keys=True))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
