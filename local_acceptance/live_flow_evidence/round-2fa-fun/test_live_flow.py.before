"""Live-flow helpers and cooldown behavior use only synthetic credentials."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from accounts_config import AccountFileError, load_delivery_accounts
from live_browser import challenge_value, extract_2fa_code, run_live
from persistence import save_session, session_state, state_db


ROW = ('Fixture---synthetic-password---fixture@example.invalid---'
       'auth-marker---login-marker---JBSWY3DPEHPK3PXP')


class LiveAccountTests(unittest.TestCase):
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


class LivePersistenceTests(unittest.TestCase):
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


if __name__ == '__main__':
    unittest.main()
