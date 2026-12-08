"""Route one synthetic page in a disposable/fixture-only Chrome profile."""
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from playwright.sync_api import sync_playwright

URL = 'https://local-fixture.invalid/'
FIXTURE = Path(__file__).with_name('fixture.html')
SCENARIOS = {'normal', 'unknown', 'interrupt', 'invalid-form', 'login-rejected', 'login-unavailable'}
FIXTURE_LOGIN = 'fixture_account'
FIXTURE_PASSWORD = 'not-a-real-password'


def fulfill_login(route, scenario):
    if scenario == 'login-unavailable':
        status = 503
    elif scenario == 'login-rejected' or route.request.post_data_json != {
        'login': FIXTURE_LOGIN, 'password': FIXTURE_PASSWORD,
    }:
        status = 401
    else:
        status = 200
    route.fulfill(status=status, body='')


@contextmanager
def open_fixture(work: Path, scenario: str, channel: str):
    if scenario not in SCENARIOS:
        raise ValueError('INVALID_FIXTURE_SCENARIO')
    body = FIXTURE.read_text(encoding='utf-8-sig').replace('__FIXTURE_SCENARIO__', scenario)
    lock = sqlite3.connect(work / 'profile-lock.sqlite', timeout=0)
    try:
        lock.execute('BEGIN IMMEDIATE')
        with sync_playwright() as playwright:
            context = playwright.chromium.launch_persistent_context(
                work / 'fixture-profile', channel=channel, headless=True,
                viewport={'width': 1024, 'height': 768}, service_workers='block',
            )
            try:
                def route_fixture(route):
                    if route.request.url == URL and route.request.is_navigation_request():
                        route.fulfill(status=200, content_type='text/html; charset=utf-8', body=body)
                    elif route.request.url == URL + 'fixture-login' and route.request.method == 'POST':
                        fulfill_login(route, scenario)
                    else:
                        route.abort()
                context.route('**/*', route_fixture)
                page = context.pages[0] if context.pages else context.new_page()
                page.set_default_timeout(5000)
                page.goto(URL, wait_until='domcontentloaded')
                yield page
            finally:
                context.close()
    finally:
        lock.close()


def click(page, selector: str) -> None:
    target = page.locator(selector)
    target.wait_for(state='visible')
    box = target.bounding_box()
    if not box:
        raise RuntimeError('FIXTURE_TARGET_NOT_VISIBLE')
    x, y = box['x'] + box['width'] / 2, box['y'] + box['height'] / 2
    page.mouse.move(x, y, steps=3)
    page.mouse.click(x, y)
