"""Browser integration of the production live state machine against local pages."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from accounts_config import load_delivery_accounts
from live_browser import browse, login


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


if __name__ == '__main__':
    unittest.main()

