"""Live-flow helpers and cooldown behavior use only synthetic credentials."""
import json
import tempfile
import unittest
import warnings
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import call, patch

from accounts_config import (AccountFileError, load_delivery_accounts,
                             load_delivery_accounts_partial)
from browser_executor import visible as fixture_visible
from browser_runtime import close_browser, launch_browser
from live_browser import (TWO_FACTOR_ROOT, challenge_value, extract_2fa_code,
                          run_live, run_live_all, safety_signal,
                          throttle_observation, visible_elements)
from persistence import (gate_state, mark_browse_slot, save_gate, save_session,
                         session_state, state_db)
from scheduler import slot_for

warnings.filterwarnings('ignore', category=ResourceWarning, module='subprocess')


ROW = ('Fixture---synthetic-password---fixture@example.invalid---'
       'auth-marker---login-marker---JBSWY3DPEHPK3PXP')


class _FrameLikeStates:
    is_displayed = True


class _ElementLikeStates:
    is_displayed = True
    has_rect = True


class _FakeElement:
    def __init__(self, states):
        self.states = states


class _FakePage:
    def __init__(self, elements):
        self.elements = elements

    def eles(self, selector, timeout=None):
        return self.elements


class LiveStateCompatibilityTests(unittest.TestCase):
    def test_visible_elements_skips_frame_states_without_has_rect(self):
        frame = _FakeElement(_FrameLikeStates())
        element = _FakeElement(_ElementLikeStates())
        page = _FakePage([frame, element])
        self.assertEqual(visible_elements(page, 'button'), [element])

    def test_fixture_visible_skips_frame_states_without_has_rect(self):
        frame = _FakeElement(_FrameLikeStates())
        element = _FakeElement(_ElementLikeStates())
        page = _FakePage([frame, element])
        self.assertIs(fixture_visible(page, 'button'), element)

    def test_only_frame_states_are_treated_as_not_visible(self):
        page = _FakePage([_FakeElement(_FrameLikeStates())])
        self.assertEqual(visible_elements(page, 'button'), [])
        self.assertIsNone(fixture_visible(page, 'button'))


class LiveAccountTests(unittest.TestCase):
    def test_partial_loader_keeps_valid_accounts_and_reports_invalid_rows(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, 'accounts.txt')
            path.write_text(ROW + '\nmalformed-row\n', encoding='utf-8')
            accounts, issues = load_delivery_accounts_partial(path)
        self.assertEqual([account.login for account in accounts], ['Fixture'])
        self.assertEqual(issues[0]['code'], 'DELIVERY_FIELD_COUNT')

    def test_two_factor_provider_is_2fa_fun(self):
        self.assertEqual(TWO_FACTOR_ROOT, 'https://2fa.fun/')

    def test_loader_maps_six_slots_without_leaking_repr(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, 'accounts.txt')
            path.write_text(ROW, encoding='utf-8')
            account = load_delivery_accounts(path)[0]
        self.assertEqual((account.login, account.email, account.factor),
                         ('Fixture', 'fixture@example.invalid', 'JBSWY3DPEHPK3PXP'))
        printed = repr(account)
        for secret in ROW.split('---')[1:]:
            self.assertNotIn(secret, printed)
        self.assertEqual(len(account.account_id), 16)

    def test_loader_rejects_malformed_or_duplicate_rows(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, 'accounts.txt')
            path.write_text(ROW + '\n' + ROW, encoding='utf-8')
            with self.assertRaises(AccountFileError) as caught:
                load_delivery_accounts(path)
        self.assertEqual(caught.exception.issues[0]['code'], 'DUPLICATE_LOGIN')
        self.assertNotIn('synthetic-password', str(caught.exception))

    def test_challenge_and_2fa_parsing(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, 'accounts.txt')
            path.write_text(ROW, encoding='utf-8')
            account = load_delivery_accounts(path)[0]
        self.assertEqual(challenge_value('Username', account), 'Fixture')
        self.assertEqual(challenge_value('电子邮件地址', account), 'fixture@example.invalid')
        self.assertEqual(extract_2fa_code('ABC|019237'), '019237')
        with self.assertRaisesRegex(RuntimeError, 'TWO_FACTOR_CODE_MISSING'):
            extract_2fa_code('no code')

    def test_visible_safety_signal_is_detected_without_bypass(self):
        with tempfile.TemporaryDirectory() as directory:
            browser = launch_browser(Path(directory, 'profile'), headless=True)
            try:
                page = browser.latest_tab
                page.get('data:text/html,<main>Verify you are human</main>')
                self.assertEqual(safety_signal(page), 'LOGIN_SAFETY_CHALLENGE')
            finally:
                close_browser(browser)

    def test_throttle_observation_is_phase_aware_and_redacted(self):
        class Page:
            url = 'https://x.com/i/jf/onboarding/web?mode=login'

            def run_js(self, _script):
                return '临时限制你的登录'

            def cookies(self, all_domains=False):
                return [{'name': 'gt'}, {'name': 'guest_id'},
                        {'name': 'auth_token'}]

        observation = throttle_observation(Page(), {'submit_count': 1})
        self.assertEqual(observation['phase'], 'after_submit')
        self.assertEqual(observation['submit_count'], 1)
        self.assertEqual(observation['marker'], '临时限制你的登录')
        self.assertEqual(observation['path'], '/i/jf/onboarding/web')
        self.assertNotIn('临时限制你的登录' + 'secret', str(observation))


class LivePersistenceTests(unittest.TestCase):
    def test_batch_reports_invalid_rows_without_starting_browser(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            accounts = root / 'accounts.txt'
            accounts.write_text('malformed-row\n', encoding='utf-8')
            result = run_live_all(accounts, root / 'work', inter_account_delay=0)
        self.assertEqual(result['status'], 'MULTI_ACCOUNT_COMPLETE')
        self.assertEqual(result['account_invalid'], 1)
        self.assertEqual(result['failed'], 0)
        self.assertEqual(result['results'][0]['error_code'], 'DELIVERY_FIELD_COUNT')

    def test_session_success_preserves_first_success_and_updates_browse(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory, 'state.sqlite')
            with state_db(database) as db:
                save_session(db, 'fixture', 'LOGIN_CONFIRMED', 'profile', success=True)
                first = session_state(db, 'fixture')
                save_session(db, 'fixture', 'AUTOMATIC_BROWSING', 'profile', success=True)
                second = session_state(db, 'fixture')
        self.assertEqual(first['first_success'], second['first_success'])
        self.assertIsNotNone(second['last_browse'])
        self.assertEqual(second['state'], 'AUTOMATIC_BROWSING')

    def test_login_success_is_persisted_without_marking_browse_complete(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory, 'state.sqlite')
            with state_db(database) as db:
                save_session(db, 'fixture', 'LOGIN_CONFIRMED', 'profile',
                             login_success=True)
                state = session_state(db, 'fixture')
        self.assertIsNotNone(state['first_success'])
        self.assertIsNotNone(state['last_login'])
        self.assertIsNone(state['last_browse'])

    def test_daily_schedule_skips_completed_slot(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            accounts = root / 'accounts.txt'
            accounts.write_text(ROW, encoding='utf-8')
            account = load_delivery_accounts(accounts)[0]
            work = root / 'work'
            work.mkdir()
            with state_db(work / 'live-state.sqlite') as db:
                save_session(db, account.account_id, 'AUTOMATIC_BROWSING',
                             str(work / 'profiles' / account.account_id),
                             login_success=True, browse_success=True)
                from datetime import datetime
                from live_browser import CLIENT_TZ
                mark_browse_slot(db, account.account_id,
                                 datetime.now(CLIENT_TZ).date().isoformat(),
                                 slot_for(1, datetime.now(CLIENT_TZ).hour))
            result = run_live(accounts, work)
        self.assertEqual(result['status'], 'BROWSE_NOT_DUE')
        self.assertEqual(result['trace'], ['BROWSE_NOT_DUE'])
        self.assertIn('plan', result)

    def test_cooldown_stops_before_browser_launch(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            accounts = root / 'accounts.txt'
            accounts.write_text(ROW, encoding='utf-8')
            account = load_delivery_accounts(accounts)[0]
            work = root / 'work'
            work.mkdir()
            retry = datetime.now(timezone.utc) + timedelta(minutes=30)
            with state_db(work / 'live-state.sqlite') as db:
                save_session(db, account.account_id, 'LOGIN_THROTTLED',
                             str(work / 'profiles' / account.account_id),
                             error_code='LOGIN_THROTTLED', retry_at=retry)
            result = run_live(accounts, work)
        self.assertEqual(result['status'], 'LOGIN_COOLDOWN')
        self.assertEqual(result['trace'], ['LOGIN_COOLDOWN'])
        self.assertNotIn('fixture@example.invalid', json.dumps(result))

    def test_multi_account_aggregate_is_sequential_and_redacted(self):
        second = ('Fixture2---other-password---fixture2@example.invalid---'
                  'other-auth---other-login---KRUGS4ZANFZSAYJA')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            accounts = root / 'accounts.txt'
            accounts.write_text(ROW + '\n' + second, encoding='utf-8')
            loaded = load_delivery_accounts(accounts)
            with patch('live_browser.run_live', side_effect=[
                    {'status': 'AUTOMATIC_BROWSING', 'account_id': loaded[0].account_id,
                     'trace': ['AUTOMATIC_BROWSING']},
                    {'status': 'LOGIN_COOLDOWN', 'account_id': loaded[1].account_id,
                     'trace': ['LOGIN_COOLDOWN']}]) as runner:
                result = run_live_all(accounts, root / 'work', browse_cycles=1,
                                      inter_account_delay=0)
        self.assertEqual(runner.call_args_list, [
            call(accounts, root / 'work', 0, 'chrome', None, 1),
            call(accounts, root / 'work', 1, 'chrome', None, 1),
        ])
        self.assertEqual((result['total'], result['automatic_browsing'],
                          result['cooldown'], result['not_due'],
                          result['failed']), (2, 1, 1, 0, 0))
        rendered = json.dumps(result)
        for row in (ROW, second):
            for field in row.split('---'):
                self.assertNotIn(field, rendered)

    def test_multi_account_cooldowns_keep_profiles_and_state_isolated(self):
        second = ('Fixture2---other-password---fixture2@example.invalid---'
                  'other-auth---other-login---KRUGS4ZANFZSAYJA')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            accounts = root / 'accounts.txt'
            accounts.write_text(ROW + '\n' + second, encoding='utf-8')
            loaded = load_delivery_accounts(accounts)
            work = root / 'work'
            work.mkdir()
            retry = datetime.now(timezone.utc) + timedelta(minutes=30)
            with state_db(work / 'live-state.sqlite') as db:
                for account in loaded:
                    save_session(db, account.account_id, 'LOGIN_THROTTLED',
                                 str(work / 'profiles' / account.account_id),
                                 error_code='LOGIN_THROTTLED', retry_at=retry)
            result = run_live_all(accounts, work, inter_account_delay=0)
            with state_db(work / 'live-state.sqlite') as db:
                states = [session_state(db, account.account_id) for account in loaded]
            profile_paths = [Path(state['profile_path']) for state in states]
        self.assertEqual([item['status'] for item in result['results']],
                         ['LOGIN_COOLDOWN', 'BATCH_DEFERRED'])
        self.assertEqual(len(set(profile_paths)), 2)
        self.assertTrue(all(path.name == account.account_id
                            for path, account in zip(profile_paths, loaded)))

    def test_throttle_opens_batch_gate_and_defers_remaining_accounts(self):
        second = ('Fixture2---other-password---fixture2@example.invalid---'
                  'other-auth---other-login---KRUGS4ZANFZSAYJA')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            accounts = root / 'accounts.txt'
            accounts.write_text(ROW + '\n' + second, encoding='utf-8')
            loaded = load_delivery_accounts(accounts)
            work = root / 'work'
            with patch('live_browser.run_live', return_value={
                    'status': 'LOGIN_THROTTLED',
                    'account_id': loaded[0].account_id,
                    'trace': ['LOGIN_THROTTLED']}) as runner:
                result = run_live_all(accounts, work, inter_account_delay=0)
            with state_db(work / 'live-state.sqlite') as db:
                gate = gate_state(db, 'login_batch')
        runner.assert_called_once_with(accounts, work, 0, 'chrome', None, 2)
        self.assertEqual([item['status'] for item in result['results']],
                         ['LOGIN_THROTTLED', 'BATCH_DEFERRED'])
        self.assertEqual(result['deferred'], 1)
        self.assertEqual(result['failed'], 1)
        self.assertEqual(gate['state'], 'LOGIN_THROTTLED')
        self.assertGreater(datetime.fromisoformat(gate['retry_at']),
                           datetime.now(timezone.utc) + timedelta(hours=5))

    def test_batch_gate_survives_restart_and_prevents_browser_launch(self):
        second = ('Fixture2---other-password---fixture2@example.invalid---'
                  'other-auth---other-login---KRUGS4ZANFZSAYJA')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            accounts = root / 'accounts.txt'
            accounts.write_text(ROW + '\n' + second, encoding='utf-8')
            work = root / 'work'
            work.mkdir()
            retry = datetime.now(timezone.utc) + timedelta(minutes=30)
            with state_db(work / 'live-state.sqlite') as db:
                save_gate(db, 'login_batch', 'LOGIN_THROTTLED', retry)
            with patch('live_browser.run_live') as runner:
                result = run_live_all(accounts, work, inter_account_delay=0)
        runner.assert_not_called()
        self.assertEqual([item['status'] for item in result['results']],
                         ['BATCH_COOLDOWN', 'BATCH_COOLDOWN'])
        self.assertEqual(result['batch_cooldown'], 2)
        self.assertEqual(result['failed'], 0)

    def test_single_account_honors_persisted_batch_gate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            accounts = root / 'accounts.txt'
            accounts.write_text(ROW, encoding='utf-8')
            work = root / 'work'
            work.mkdir()
            retry = datetime.now(timezone.utc) + timedelta(minutes=30)
            with state_db(work / 'live-state.sqlite') as db:
                save_gate(db, 'login_batch', 'LOGIN_THROTTLED', retry)
            result = run_live(accounts, work)
        self.assertEqual(result['status'], 'BATCH_COOLDOWN')
        self.assertEqual(result['trace'], ['BATCH_COOLDOWN'])


if __name__ == '__main__':
    unittest.main()
