import tempfile
import unittest
from datetime import date
from pathlib import Path

from accounts_config import audit_accounts
from main import ROOT, run_demo
from persistence import action_state, state_db
from scheduler import account_day, phase, slot_for, target_seconds, weekly_due
from schedule_simulation import simulate_accounts_file


class ScheduleTests(unittest.TestCase):
    def test_phase_boundaries_and_week(self):
        bounds = [(1, 0, False), (3, 0, False), (4, 0, True), (7, 0, True),
                  (8, 1, False), (14, 1, False), (15, 3, True)]
        for day, searches, follow in bounds:
            with self.subTest(day=day):
                self.assertEqual((phase(day).searches, phase(day).follow), (searches, follow))
        self.assertEqual(phase(8, search_branch=False).searches, 0)
        self.assertEqual(phase(3).minutes, (10, 15))
        self.assertEqual(phase(15).minutes, (10, 15))
        for day in (1, 7, 15):
            value = target_seconds(phase(day, account_id='acct'), 'acct', day)
            self.assertGreaterEqual(value, 600)
            self.assertLessEqual(value, 900)
        for day in (8, 14):
            value = target_seconds(phase(day, account_id='acct'), 'acct', day)
            self.assertGreaterEqual(value, 300)
            self.assertLessEqual(value, 600)
        self.assertNotEqual(
            target_seconds(phase(15, account_id='acct'), 'acct', 15),
            target_seconds(phase(16, account_id='acct'), 'acct', 16))
        self.assertEqual(slot_for(8, 9), 'morning')
        self.assertEqual(slot_for(8, 13), 'afternoon')
        self.assertEqual(phase(15, account_id='acct').searches in (1, 2, 3), True)
        self.assertIn(phase(15, account_id='acct').follow, (True, False))
        self.assertEqual(account_day(date(2026, 12, 1), date(2026, 12, 4)), 4)
        self.assertFalse(weekly_due(date(2026, 12, 7), date(2026, 12, 8)))
        self.assertTrue(weekly_due(date(2026, 12, 6), date(2026, 12, 7)))
        with self.assertRaises(ValueError):
            phase(0)


class AccountsTests(unittest.TestCase):
    def test_accounts_file_simulates_all_fifteen_days(self):
        report = simulate_accounts_file(ROOT.parent / 'accounts.txt', date(2026, 12, 10))
        self.assertEqual(report['status'], 'SIMULATION_COMPLETE')
        self.assertEqual(report['accounts'], 4)
        self.assertEqual(report['invalid_rows'], [])
        for result in report['results']:
            self.assertEqual(result['session_count'], 22)
            self.assertEqual([s['day'] for s in result['sessions'][:3]], [1, 2, 3])
            self.assertEqual([s['slot'] for s in result['sessions'][7:9]],
                             ['morning', 'afternoon'])
            self.assertEqual(result['sessions'][-1]['day'], 15)

    def test_reports_only_line_and_code(self):
        valid = 'Example:<X_PASSWORD_REF>:example@example.invalid:-/-/-/-/-/-'
        duplicate = valid.replace('Example:', '@example:')
        plaintext = valid.replace('<X_PASSWORD_REF>', 'synthetic-do-not-print')
        with tempfile.TemporaryDirectory(dir=ROOT) as directory:
            audit = Path(directory, 'synthetic.txt')
            audit.write_text(f'\ufeff# comment\n{valid}\n{duplicate}\n{plaintext}\nmissing\n', encoding='utf-8')
            result = audit_accounts(audit)
            self.assertEqual(result, {'accepted': 1, 'rejected': 3, 'issues': [
                {'line': 3, 'code': 'DUPLICATE_LOGIN'},
                {'line': 4, 'code': 'SECRET_REFERENCE_REQUIRED'},
                {'line': 5, 'code': 'FIELD_COUNT'},
            ]})


class BrowserTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)

    def test_normal_fixture(self):
        report = run_demo(self.work, 15, 'normal', 'chrome')
        self.assertEqual(report['status'], 'COMPLETE')
        self.assertEqual(report['trace'], [
            'INITIALIZE', 'BROWSER_START', 'LOGIN', 'TOTP_FIXTURE',
            'EMAIL_VERIFICATION_FIXTURE', 'BROWSE', 'SEARCH_COLLECT',
            'SEARCH_COLLECT', 'SEARCH_COLLECT', 'FOLLOW', 'SETTLE', 'SLEEP',
        ])
        self.assertEqual(len(report['visible_search_results']), 3)

    def test_login_failures_stop_before_browsing_and_persist_status(self):
        for scenario, expected in [('invalid-form', 'LOGIN_FORM_INVALID'),
                                   ('login-rejected', 'LOGIN_REJECTED'),
                                   ('login-unavailable', 'LOGIN_RETRYABLE')]:
            with self.subTest(scenario=scenario):
                report = run_demo(self.work, 15, scenario, 'chrome')
                self.assertEqual(report['status'], expected)
                self.assertEqual(report['trace'], ['INITIALIZE', 'BROWSER_START', 'LOGIN', expected])
                self.assertEqual(report['visible_search_results'], [])
                with state_db(self.work / 'state.sqlite') as db:
                    self.assertEqual(db.execute('SELECT state FROM run').fetchone(), (expected,))

    def test_login_recovers_when_fixture_service_returns(self):
        first = run_demo(self.work, 1, 'login-unavailable', 'chrome')
        self.assertEqual(first['status'], 'LOGIN_RETRYABLE')
        recovered = run_demo(self.work, 1, 'normal', 'chrome')
        self.assertEqual(recovered['status'], 'COMPLETE')
        self.assertLess(recovered['trace'].index('EMAIL_VERIFICATION_FIXTURE'),
                        recovered['trace'].index('BROWSE'))
        self.assertNotIn('SEARCH_COLLECT', recovered['trace'])

    def test_unknown_challenge_pauses_before_tasks(self):
        report = run_demo(self.work, 4, 'unknown', 'chrome')
        self.assertEqual(report['status'], 'PAUSED_REVIEW')
        self.assertEqual(report['trace'][-2:], ['LOGIN', 'PAUSED_REVIEW'])
        self.assertEqual(report['visible_search_results'], [])

    def test_interrupted_follow_reconciles_from_page_after_restart(self):
        first = run_demo(self.work, 4, 'interrupt', 'chrome')
        self.assertEqual(first['status'], 'PENDING_RECONCILIATION')
        with state_db(self.work / 'state.sqlite') as db:
            self.assertEqual(action_state(db, 'fixture_account:4:follow'), 'UNKNOWN')
        restarted = run_demo(self.work, 4, 'normal', 'chrome')
        self.assertEqual(restarted['status'], 'COMPLETE')
        self.assertNotIn('LOGIN', restarted['trace'])
        with state_db(self.work / 'state.sqlite') as db:
            self.assertEqual(action_state(db, 'fixture_account:4:follow'), 'CONFIRMED')

    def test_browser_launch_error_is_recorded(self):
        report = run_demo(self.work, 1, 'normal', 'invalid-fixture-channel')
        self.assertEqual(report['status'], 'ERROR')
        self.assertEqual(report['trace'][-1], 'EXCEPTION_RECORDED')


if __name__ == '__main__':
    unittest.main()
