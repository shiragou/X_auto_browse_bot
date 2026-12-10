"""DrissionPage integration of the production live state machine on local pages."""
import tempfile
import threading
import unittest
import warnings
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from accounts_config import load_delivery_accounts
from browser_runtime import close_browser, launch_browser
from live_browser import (LiveFlowError, browse, cookie_snapshot, login,
                          run_live)
from persistence import session_state, state_db

warnings.filterwarnings('ignore', category=ResourceWarning, module='subprocess')

ROW = ('Fixture---synthetic-password---fixture@example.invalid---'
       'auth-marker---login-marker---JBSWY3DPEHPK3PXP')

LEGACY_HTML = '''<!doctype html><html><body><main id="app"></main><script>
const app=document.getElementById('app');
function form(name,type='text',prompt=''){
 app.innerHTML=`<form>${prompt}<input name="${name}" type="${type}"><button type="submit">Continue</button></form>`;
 app.querySelector('form').onsubmit=e=>{e.preventDefault(); next(name)};
}
function next(name){
 if(name==='username') form('username_or_email');
 else if(name==='username_or_email') form('challenge_response','text','Username');
 else if(name==='challenge_response') form('password','password');
 else if(name==='password') {app.innerHTML='<form><input name="totp_code" autocomplete="one-time-code"><button type="submit">Continue</button></form>';app.querySelector('form').onsubmit=e=>{e.preventDefault(); next('totp_code')}}
 else app.innerHTML='<a data-testid="AppTabBar_Home_Link" href="#home">Home</a><a data-testid="AppTabBar_Explore_Link" href="#explore">Explore</a><div style="height:3000px">Timeline</div>';
}
form('username');
</script></body></html>'''

LANDING_HTML = '''<!doctype html><html><body>
<main><a data-testid="loginButton" href="/__TARGET__">Log in</a></main>
</body></html>'''

TWO_FACTOR_HTML = '''<!doctype html><html><body>
<form id="form_secret"><textarea id="SECRET2FA"></textarea><button type="submit">获取验证码</button></form>
<input placeholder="验证码">
<script>form_secret.onsubmit=e=>{e.preventDefault();document.querySelector('[placeholder="验证码"]').value='019237'}</script></body></html>'''

DIRECT_PASSWORD_HTML = '''<!doctype html><html><body><main id="app"></main><script>
const app=document.getElementById('app');
function form(name,type='text'){app.innerHTML=`<form><input name="${name}" type="${type}"><button type="submit">Continue</button></form>`;app.querySelector('form').onsubmit=e=>{e.preventDefault();next(name)}}
function next(name){if(name==='username')form('password','password');else if(name==='password')form('totp_code');else app.innerHTML='<a data-testid="AppTabBar_Home_Link" href="#home">Home</a>'}
form('username');
</script></body></html>'''

JETFUEL_HTML = '''<!doctype html><html><body><main id="app"><form>
<input name="username_or_email"><input name="password" type="password">
<div id="continue"><p>Continue</p></div></form></main><script>
setTimeout(()=>document.cookie='gt=fixture-guest;path=/',150);
document.getElementById('continue').onclick=()=>{app.innerHTML='<form><input name="totp_code" autocomplete="one-time-code"><button type="submit">Continue</button></form>';app.querySelector('form').onsubmit=e=>{e.preventDefault();app.innerHTML='<a data-testid="AppTabBar_Home_Link" href="#home">Home</a><a data-testid="AppTabBar_Explore_Link" href="#explore">Explore</a>'}};
</script></body></html>'''

JETFUEL_STAGED_HTML = '''<!doctype html><html><body><main id="app"><form>
<input name="username_or_email"><input name="password" type="password" inert>
<div id="continue"><p>Continue</p></div></form></main><script>
document.cookie='gt=fixture-guest;path=/';
document.getElementById('continue').onclick=()=>{const password=document.querySelector('[name="password"]');if(password.hasAttribute('inert')){password.removeAttribute('inert');return}app.innerHTML='<form><input name="totp_code" autocomplete="one-time-code"><button type="submit">Continue</button></form>';app.querySelector('form').onsubmit=e=>{e.preventDefault();app.innerHTML='<a data-testid="AppTabBar_Home_Link" href="#home">Home</a>'}};
</script></body></html>'''

JETFUEL_RERENDER_HTML = '''<!doctype html><html><body><main id="app"><form>
<input name="username_or_email"><input name="password" type="password">
<div id="continue"><p>Continue</p></div></form></main><script>
setTimeout(()=>document.cookie='gt=fixture-guest;path=/',150);
let attempts=0;
document.getElementById('continue').onclick=()=>{app.innerHTML='<form><input name="totp_code" autocomplete="one-time-code"><button type="submit">Continue</button></form>';app.querySelector('form').onsubmit=e=>{e.preventDefault();attempts++;if(attempts===1){app.innerHTML='<form>Invalid verification code<input name="totp_code" autocomplete="one-time-code"><button type="submit">Continue</button></form>';app.querySelector('form').onsubmit=e=>{e.preventDefault();app.innerHTML='<a data-testid="AppTabBar_Home_Link" href="#home">Home</a>'}}else app.innerHTML='<a data-testid="AppTabBar_Home_Link" href="#home">Home</a>'}};
</script></body></html>'''

CALLBACK_HTML = '''<!doctype html><html><body><main id="app"><form>
<input name="username_or_email"><input name="password" type="password">
<div id="continue"><p>Continue</p></div></form></main><script>
document.cookie='gt=fixture-guest;path=/';
document.getElementById('continue').onclick=()=>{app.innerHTML='<form><input name="totp_code" autocomplete="one-time-code"><button type="submit">Continue</button></form>';app.querySelector('form').onsubmit=e=>{e.preventDefault();document.cookie='auth_token=fixture-auth;path=/';location.href='/callback?next=%2Fhome'}};
</script></body></html>'''

AUTH_HOME_HTML = '''<!doctype html><html><body><main id="app">
<a data-testid="AppTabBar_Home_Link" href="/home">Home</a>
<a data-testid="AppTabBar_Explore_Link" href="/explore">Explore</a>
<input data-testid="SearchBox_Search_Input" placeholder="Search">
<button data-testid="UserCell-follow">Follow</button>
<div style="height:3000px">Timeline</div></main></body></html>'''


class LiveFixtureHandler(BaseHTTPRequestHandler):
    requests = []

    def do_GET(self):
        parsed = urlsplit(self.path)
        type(self).requests.append(parsed.path)
        if parsed.path == '/':
            target = parse_qs(parsed.query).get('target', ['legacy'])[0]
            body = LANDING_HTML.replace('__TARGET__', target)
        elif parsed.path.startswith('/2fa'):
            body = TWO_FACTOR_HTML
        elif self.path.startswith('/direct'):
            body = DIRECT_PASSWORD_HTML
        elif self.path.startswith('/jetfuel-staged'):
            body = JETFUEL_STAGED_HTML
        elif parsed.path.startswith('/jetfuel-rerender'):
            body = JETFUEL_RERENDER_HTML
        elif parsed.path == '/callback-login':
            body = CALLBACK_HTML
        elif parsed.path.startswith('/callback'):
            self.send_response(302)
            self.send_header('Location', '/home')
            self.end_headers()
            return
        elif parsed.path in ('/home', '/explore'):
            body = AUTH_HOME_HTML
        elif parsed.path.startswith('/jetfuel'):
            body = JETFUEL_HTML
        else:
            body = LEGACY_HTML
        encoded = body.encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, format, *args):
        return


class LiveBrowserIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(('127.0.0.1', 0), LiveFixtureHandler)
        LiveFixtureHandler.requests.clear()
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def url(self, path=''):
        return f'http://127.0.0.1:{self.server.server_port}/{path}'

    @staticmethod
    def account(root: Path):
        account_file = root / 'accounts.txt'
        account_file.write_text(ROW, encoding='utf-8')
        return account_file, load_delivery_accounts(account_file)[0]

    def run_login(self, path: str, root: Path, diagnostics=None):
        _, account = self.account(root)
        trace = []
        browser = launch_browser(root / 'profile', headless=True)
        try:
            with patch('live_browser.X_ROOT', self.url('?target=' + path)), \
                 patch('live_browser.TWO_FACTOR_ROOT', self.url('2fa')):
                result = login(browser.latest_tab, browser, account, trace.append,
                               diagnostics)
            return result, trace
        finally:
            close_browser(browser)

    def test_login_2fa_and_browse_state_sequence(self):
        LiveFixtureHandler.requests.clear()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _, account = self.account(root)
            trace = []
            browser = launch_browser(root / 'profile', headless=True)
            try:
                with patch('live_browser.X_ROOT', self.url('?target=legacy')), \
                     patch('live_browser.TWO_FACTOR_ROOT', self.url('2fa')):
                    self.assertEqual(login(browser.latest_tab, browser, account,
                                           trace.append), 'READY')
                    browse(browser.latest_tab, trace.append, 1)
            finally:
                close_browser(browser)
        self.assertEqual(trace, [
            'LOGIN_IDENTIFIER', 'LOGIN_KNOWLEDGE_CHECK', 'LOGIN_PASSWORD',
            'TWO_FACTOR_REQUEST', 'TWO_FACTOR_CODE_ACQUIRED', 'LOGIN_CONFIRMED',
            'BROWSE_STARTED', 'BROWSE_EXPLORE', 'AUTOMATIC_BROWSING',
        ])
        self.assertEqual(LiveFixtureHandler.requests[0], '/')

    def test_2fa_callback_preserves_session_redirects_home_and_runs_actions(self):
        LiveFixtureHandler.requests.clear()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _, account = self.account(root)
            trace = []
            browser = launch_browser(root / 'profile', headless=True)
            try:
                with patch('live_browser.X_ROOT', self.url('?target=callback-login')), \
                     patch('live_browser.TWO_FACTOR_ROOT', self.url('2fa')):
                    self.assertEqual(login(browser.latest_tab, browser, account,
                                           trace.append), 'READY')
                    self.assertEqual(cookie_snapshot(browser.latest_tab)['path'], '/home')
                    self.assertTrue(cookie_snapshot(browser.latest_tab)['has_authenticated_cookie'])
                    browse(browser.latest_tab, trace.append, 1,
                           plan=type('Plan', (), {'searches': 1, 'follow': True})(),
                           account=account)
            finally:
                close_browser(browser)
        self.assertIn('/callback', LiveFixtureHandler.requests)
        self.assertIn('/home', LiveFixtureHandler.requests)
        self.assertIn('SEARCH_COLLECT', trace)
        self.assertIn('FOLLOW', trace)
        self.assertEqual(trace[-1], 'AUTOMATIC_BROWSING')

    def test_run_live_persists_login_and_starts_browsing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            account_file, account = self.account(root)
            work = root / 'work'
            LiveFixtureHandler.requests.clear()
            with patch('live_browser.X_ROOT', self.url('?target=legacy')), \
                 patch('live_browser.TWO_FACTOR_ROOT', self.url('2fa')), \
                 patch('live_browser.configured_proxy', return_value=None):
                result = run_live(account_file, work, browse_cycles=1, headless=True,
                                  browse_seconds=0)
            with state_db(work / 'live-state.sqlite') as db:
                state = session_state(db, account.account_id)
        self.assertEqual(result['status'], 'AUTOMATIC_BROWSING')
        self.assertIn('LOGIN_CONFIRMED', result['trace'])
        self.assertIn('BROWSE_STARTED', result['trace'])
        self.assertEqual(result['diagnostics']['flow'], 'legacy')
        self.assertEqual(state['state'], 'AUTOMATIC_BROWSING')
        self.assertIsNotNone(state['first_success'])
        self.assertIsNotNone(state['last_login'])
        self.assertIsNotNone(state['last_browse'])

    def test_run_live_persists_callback_session_and_home_redirect(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            account_file, account = self.account(root)
            work = root / 'work'
            LiveFixtureHandler.requests.clear()
            with patch('live_browser.X_ROOT', self.url('?target=callback-login')), \
                 patch('live_browser.TWO_FACTOR_ROOT', self.url('2fa')), \
                 patch('live_browser.configured_proxy', return_value=None):
                result = run_live(account_file, work, browse_cycles=1, headless=True,
                                  browse_seconds=0)
            with state_db(work / 'live-state.sqlite') as db:
                state = session_state(db, account.account_id)
        self.assertEqual(result['status'], 'AUTOMATIC_BROWSING')
        self.assertEqual(state['state'], 'AUTOMATIC_BROWSING')
        self.assertIn('/callback', LiveFixtureHandler.requests)
        self.assertIn('/home', LiveFixtureHandler.requests)
        self.assertIsNotNone(state['first_success'])
        self.assertIsNotNone(state['last_browse'])

    def test_login_accepts_direct_password_after_identifier(self):
        with tempfile.TemporaryDirectory() as directory:
            result, trace = self.run_login('direct', Path(directory))
        self.assertEqual(result, 'READY')
        self.assertIn('LOGIN_PASSWORD', trace)
        self.assertIn('LOGIN_CONFIRMED', trace)

    def test_jetfuel_submits_credentials_together_once(self):
        diagnostics = {}
        with tempfile.TemporaryDirectory() as directory:
            result, trace = self.run_login('jetfuel', Path(directory), diagnostics)
        self.assertEqual(result, 'READY')
        self.assertEqual(diagnostics['flow'], 'jetfuel')
        self.assertEqual(diagnostics['submit_count'], 2)
        self.assertTrue(diagnostics['guest_context']['has_guest_token'])
        self.assertEqual(trace, [
            'LOGIN_IDENTIFIER', 'LOGIN_PASSWORD', 'TWO_FACTOR_REQUEST',
            'TWO_FACTOR_CODE_ACQUIRED', 'LOGIN_CONFIRMED',
        ])
        rendered = str(diagnostics)
        self.assertNotIn('synthetic-password', rendered)
        self.assertNotIn('JBSWY3DPEHPK3PXP', rendered)

    def test_jetfuel_missing_guest_context_stops_before_submission(self):
        diagnostics = {}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _, account = self.account(root)
            trace = []
            browser = launch_browser(root / 'profile', headless=True)
            try:
                missing = {'cookie_names': [], 'has_guest_token': False,
                           'has_authenticated_cookie': False, 'path': '/'}
                with patch('live_browser.X_ROOT', self.url('?target=jetfuel')), \
                     patch('live_browser.wait_for_guest_context', return_value=missing):
                    with self.assertRaisesRegex(LiveFlowError,
                                                'LOGIN_STAGE_TIMEOUT'):
                        login(browser.latest_tab, browser, account, trace.append,
                              diagnostics)
            finally:
                close_browser(browser)
        self.assertEqual(trace, [])
        self.assertEqual(diagnostics['submit_count'], 0)

    def test_jetfuel_staged_password_follows_inert_field_transition(self):
        diagnostics = {}
        with tempfile.TemporaryDirectory() as directory:
            result, trace = self.run_login('jetfuel-staged', Path(directory),
                                           diagnostics)
        self.assertEqual(result, 'READY')
        self.assertEqual(diagnostics['flow'], 'jetfuel_staged')
        self.assertEqual(diagnostics['submit_count'], 3)
        self.assertEqual(trace, [
            'LOGIN_IDENTIFIER', 'LOGIN_PASSWORD', 'TWO_FACTOR_REQUEST',
            'TWO_FACTOR_CODE_ACQUIRED', 'LOGIN_CONFIRMED',
        ])

    def test_jetfuel_retry_reacquires_rerendered_two_factor_field(self):
        diagnostics = {}
        with tempfile.TemporaryDirectory() as directory:
            result, trace = self.run_login('jetfuel-rerender', Path(directory),
                                           diagnostics)
        self.assertEqual(result, 'READY')
        self.assertIn('TWO_FACTOR_RETRY', trace)
        self.assertEqual(trace[-1], 'LOGIN_CONFIRMED')


if __name__ == '__main__':
    unittest.main()
