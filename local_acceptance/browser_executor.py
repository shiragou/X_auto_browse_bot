"""Serve one synthetic page to DrissionPage in an isolated Chrome profile."""
import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from browser_runtime import close_browser, free_local_port, launch_browser

FIXTURE = Path(__file__).with_name('fixture.html')
SCENARIOS = {'normal', 'unknown', 'interrupt', 'invalid-form',
             'login-rejected', 'login-unavailable'}
FIXTURE_LOGIN = 'fixture_account'
FIXTURE_PASSWORD = 'not-a-real-password'


class FixtureServer(HTTPServer):
    allow_reuse_address = True


def fixture_handler(body: str, scenario: str):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != '/':
                self.send_error(404)
                return
            encoded = body.encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def do_POST(self):
            if self.path != '/fixture-login':
                self.send_error(404)
                return
            length = int(self.headers.get('Content-Length', 0))
            try:
                submitted = json.loads(self.rfile.read(length) or b'{}')
            except (json.JSONDecodeError, UnicodeDecodeError):
                submitted = {}
            if scenario == 'login-unavailable':
                status = 503
            elif scenario == 'login-rejected' or submitted != {
                    'login': FIXTURE_LOGIN, 'password': FIXTURE_PASSWORD}:
                status = 401
            else:
                status = 200
            self.send_response(status)
            self.send_header('Content-Length', '0')
            self.end_headers()

        def log_message(self, format, *args):
            return

    return Handler


def fixture_port(work: Path) -> int:
    path = work / 'fixture-port.txt'
    if path.exists():
        return int(path.read_text(encoding='ascii'))
    port = free_local_port()
    path.write_text(str(port), encoding='ascii')
    return port


@contextmanager
def open_fixture(work: Path, scenario: str, channel: str):
    if scenario not in SCENARIOS:
        raise ValueError('INVALID_FIXTURE_SCENARIO')
    body = FIXTURE.read_text(encoding='utf-8-sig').replace(
        '__FIXTURE_SCENARIO__', scenario)
    lock = sqlite3.connect(work / 'profile-lock.sqlite', timeout=0)
    server = None
    browser = None
    thread = None
    try:
        lock.execute('BEGIN IMMEDIATE')
        port = fixture_port(work)
        server = FixtureServer(('127.0.0.1', port), fixture_handler(body, scenario))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        browser = launch_browser(work / 'fixture-profile', channel, headless=True)
        page = browser.latest_tab
        if not page.get(f'http://127.0.0.1:{port}/', timeout=15):
            raise RuntimeError('FIXTURE_LOAD_FAILED')
        yield page
    finally:
        if browser:
            close_browser(browser)
        if server:
            server.shutdown()
            server.server_close()
        if thread:
            thread.join(timeout=5)
        lock.close()


def _is_visible_element(element) -> bool:
    states = element.states
    return bool(getattr(states, 'is_displayed', False)
                and getattr(states, 'has_rect', False))


def visible(page, selector: str):
    for element in page.eles(f'css:{selector}', timeout=.1):
        if _is_visible_element(element):
            return element
    return None


def wait_visible(page, selectors: tuple[str, ...] | str, timeout: float = 5):
    selectors = (selectors,) if isinstance(selectors, str) else selectors
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for selector in selectors:
            element = visible(page, selector)
            if element:
                return element
        time.sleep(.05)
    raise RuntimeError('FIXTURE_WAIT_TIMEOUT')


def click(page, selector: str) -> None:
    target = wait_visible(page, selector)
    page.actions.move_to(target, duration=.1).click()
