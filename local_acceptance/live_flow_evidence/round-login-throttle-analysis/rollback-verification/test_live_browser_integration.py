"""Browser integration of the production live state machine against local pages."""
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from accounts_config import load_delivery_accounts
from live_browser import browse, login, run_live
from persistence import session_state, state_db


X_HTML = '''<!doctype html><html><body><main id="app"></main><script>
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


class LiveFixtureHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = TWO_FACTOR_HTML if self.path.startswith('/2fa') else X_HTML
        encoded = body.encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, format, *args):
        return


class LiveBrowserIntegrationTests(unittest.TestCase):
    def test_login_2fa_and_browse_state_sequence(self):
        row = ('Fixture---synthetic-password---fixture@example.invalid---'
               'auth-marker---login-marker---JBSWY3DPEHPK3PXP')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            account_file = root / 'accounts.txt'
            account_file.write_text(row, encoding='utf-8')
            account = load_delivery_accounts(account_file)[0]
            trace = []
            with sync_playwright() as playwright:
                context = playwright.chromium.launch_persistent_context(
                    root / 'profile', channel='chrome', headless=True)
                try:
                    def route(route):
                        if route.request.url.startswith('https://fixture-x.invalid/'):
                            route.fulfill(status=200, content_type='text/html; charset=utf-8', body=X_HTML)
                        elif route.request.url.startswith('https://fixture-x-direct.invalid/'):
                            route.fulfill(status=200, content_type='text/html; charset=utf-8',
                                          body=DIRECT_PASSWORD_HTML)
                        elif route.request.url.startswith('https://fixture-2fa.invalid/'):
                            route.fulfill(status=200, content_type='text/html; charset=utf-8',
                                          body=TWO_FACTOR_HTML)
                        else:
                            route.abort()
                    context.route('**/*', route)
                    page = context.pages[0] if context.pages else context.new_page()
                    with patch('live_browser.X_ROOT', 'https://fixture-x.invalid/'), \
                         patch('live_browser.TWO_FACTOR_ROOT', 'https://fixture-2fa.invalid/'):
                        self.assertEqual(login(page, context, account, trace.append), 'READY')
                        browse(page, trace.append, 1)
                finally:
                    context.close()
        self.assertEqual(trace, [
            'LOGIN_IDENTIFIER', 'LOGIN_KNOWLEDGE_CHECK', 'LOGIN_PASSWORD',
            'TWO_FACTOR_REQUEST', 'TWO_FACTOR_CODE_ACQUIRED', 'LOGIN_CONFIRMED',
            'BROWSE_STARTED', 'BROWSE_EXPLORE', 'AUTOMATIC_BROWSING',
        ])

    def test_run_live_persists_login_and_starts_browsing(self):
        row = ('Fixture---synthetic-password---fixture@example.invalid---'
               'auth-marker---login-marker---JBSWY3DPEHPK3PXP')
        server = HTTPServer(('127.0.0.1', 0), LiveFixtureHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                account_file = root / 'accounts.txt'
                account_file.write_text(row, encoding='utf-8')
                work = root / 'work'
                x_root = f'http://127.0.0.1:{server.server_port}/'
                factor_root = f'http://127.0.0.1:{server.server_port}/2fa'
                with patch('live_browser.X_ROOT', x_root), \
                     patch('live_browser.TWO_FACTOR_ROOT', factor_root), \
                     patch('live_browser.configured_proxy', return_value=None):
                    result = run_live(account_file, work, browse_cycles=1,
                                      headless=True)
                account = load_delivery_accounts(account_file)[0]
                with state_db(work / 'live-state.sqlite') as db:
                    state = session_state(db, account.account_id)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
        self.assertEqual(result['status'], 'AUTOMATIC_BROWSING')
        self.assertIn('LOGIN_CONFIRMED', result['trace'])
        self.assertIn('BROWSE_STARTED', result['trace'])
        self.assertEqual(state['state'], 'AUTOMATIC_BROWSING')
        self.assertIsNotNone(state['first_success'])
        self.assertIsNotNone(state['last_login'])
        self.assertIsNotNone(state['last_browse'])

    def test_login_accepts_direct_password_after_identifier(self):
        row = ('Fixture---synthetic-password---fixture@example.invalid---'
               'auth-marker---login-marker---JBSWY3DPEHPK3PXP')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            account_file = root / 'accounts.txt'
            account_file.write_text(row, encoding='utf-8')
            account = load_delivery_accounts(account_file)[0]
            trace = []
            with sync_playwright() as playwright:
                context = playwright.chromium.launch_persistent_context(
                    root / 'profile', channel='chrome', headless=True)
                try:
                    def route(route):
                        if route.request.url.startswith('https://fixture-x-direct.invalid/'):
                            route.fulfill(status=200, content_type='text/html; charset=utf-8',
                                          body=DIRECT_PASSWORD_HTML)
                        elif route.request.url.startswith('https://fixture-2fa.invalid/'):
                            route.fulfill(status=200, content_type='text/html; charset=utf-8',
                                          body=TWO_FACTOR_HTML)
                        else:
                            route.abort()
                    context.route('**/*', route)
                    page = context.pages[0] if context.pages else context.new_page()
                    with patch('live_browser.X_ROOT', 'https://fixture-x-direct.invalid/'), \
                         patch('live_browser.TWO_FACTOR_ROOT', 'https://fixture-2fa.invalid/'):
                        self.assertEqual(login(page, context, account, trace.append), 'READY')
                finally:
                    context.close()
        self.assertIn('LOGIN_PASSWORD', trace)
        self.assertIn('LOGIN_CONFIRMED', trace)


if __name__ == '__main__':
    unittest.main()

