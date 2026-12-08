"""Live X page login, persistent session validation, and finite browser-only browsing."""
import os
import re
import sqlite3
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error as BrowserError
from playwright.sync_api import TimeoutError as BrowserTimeout
from playwright.sync_api import sync_playwright

from accounts_config import AccountFileError, DeliveryAccount, load_delivery_accounts
from persistence import save_session, session_state, state_db, transition
from scheduler import account_day, phase, weekly_due

X_ROOT = 'https://x.com/'
TWO_FACTOR_ROOT = 'https://2fa.fun/'
LOGIN_LIMIT_MARKERS = ('临时限制你的登录', 'temporarily limited your login')
PASSWORD_ERROR_MARKERS = ('密码错误', '密码不正确', 'incorrect password', 'wrong password')
SAFETY_CHALLENGE_MARKERS = (
    'verify you are human', 'checking your browser', '验证你是人类',
    '验证您是人类', '请完成安全验证', 'unusual activity',
    'suspicious activity',
)
SAFETY_CHALLENGE_SELECTORS = (
    'iframe[src*="arkoselabs"]', 'iframe[src*="arkose"]',
    'iframe[src*="challenges.cloudflare.com"]',
    'input[name="cf-turnstile-response"]', '[data-testid*="captcha"]',
)
COOLDOWN_STATES = (
    'LOGIN_THROTTLED', 'LOGIN_SAFETY_CHALLENGE', 'LOGIN_STAGE_TIMEOUT',
)


class LiveFlowError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def page_path(url: str) -> str:
    parsed = urlsplit(url)
    return parsed.path or '/'


def extract_2fa_code(text: str) -> str:
    match = re.search(r'(?<!\d)(\d{6})(?!\d)', text)
    if not match:
        raise LiveFlowError('TWO_FACTOR_CODE_MISSING')
    return match.group(1)


def challenge_value(prompt: str, account: DeliveryAccount) -> str:
    lowered = prompt.casefold()
    if any(marker in lowered for marker in ('email', 'e-mail', '电子邮件', '邮件', '邮箱')):
        return account.email
    return account.login.lstrip('@')


def windows_proxy() -> str | None:
    if sys.platform != 'win32':
        return None
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                        r'Software\Microsoft\Windows\CurrentVersion\Internet Settings') as key:
        enabled = winreg.QueryValueEx(key, 'ProxyEnable')[0]
        if not enabled:
            return None
        configured = winreg.QueryValueEx(key, 'ProxyServer')[0]
    if '=' in configured:
        values = dict(part.split('=', 1) for part in configured.split(';') if '=' in part)
        configured = values.get('https') or values.get('http') or next(iter(values.values()))
    if configured.startswith(('http://', 'https://', 'socks5://')):
        return configured
    return 'socks5://' + configured


def configured_proxy(override: str | None) -> str | None:
    return override or windows_proxy() or os.environ.get('HTTPS_PROXY') or os.environ.get('HTTP_PROXY')


def visible_page_text(page) -> str:
    try:
        return page.locator('body').inner_text(timeout=5000).casefold()
    except BrowserError:
        return ''


def has_login_limit(page, text: str | None = None) -> bool:
    text = visible_page_text(page) if text is None else text
    return any(marker.casefold() in text for marker in LOGIN_LIMIT_MARKERS)


def safety_signal(page) -> str | None:
    """Return a visible safety signal; never suppress or alter the signal."""
    text = visible_page_text(page)
    if any(marker.casefold() in text for marker in SAFETY_CHALLENGE_MARKERS):
        return 'LOGIN_SAFETY_CHALLENGE'
    for selector in SAFETY_CHALLENGE_SELECTORS:
        locator = page.locator(selector)
        if locator.count() and locator.first.is_visible():
            return 'LOGIN_SAFETY_CHALLENGE'
    if '/i/ocf_arkose_challenge' in page.url:
        return 'LOGIN_SAFETY_CHALLENGE'
    return None


def is_authenticated(page) -> bool:
    home = page.locator('a[data-testid="AppTabBar_Home_Link"]')
    return home.count() > 0 and home.first.is_visible()


def type_and_submit(page, field, value: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise LiveFlowError('LOGIN_FORM_INVALID')
    field.wait_for(state='visible', timeout=20_000)
    if not field.is_enabled():
        raise LiveFlowError('LOGIN_FORM_INVALID')
    field.click()
    page.keyboard.press('Control+a')
    page.keyboard.type(value, delay=25)
    form = field.locator('xpath=ancestor::form')
    if form.count() != 1:
        raise LiveFlowError('LOGIN_FORM_INVALID')
    button = form.locator('button[type="submit"]:visible')
    if button.count() != 1:
        raise LiveFlowError('LOGIN_FORM_INVALID')
    if not button.is_enabled():
        raise LiveFlowError('LOGIN_FORM_INVALID')
    button.click()


def wait_for_any(page, selectors: tuple[str, ...], timeout: int = 20_000):
    deadline = time.monotonic() + timeout / 1000
    while time.monotonic() < deadline:
        signal = safety_signal(page)
        if signal:
            raise LiveFlowError(signal)
        for selector in selectors:
            locator = page.locator(selector)
            if locator.count() and locator.first.is_visible():
                return selector, locator.first
        text = visible_page_text(page)
        if has_login_limit(page, text):
            raise LiveFlowError('LOGIN_THROTTLED')
        page.wait_for_timeout(250)
    raise LiveFlowError('LOGIN_STAGE_TIMEOUT')


def acquire_2fa_code(context, seed: str) -> str:
    page = context.new_page()
    try:
        page.goto(TWO_FACTOR_ROOT, wait_until='domcontentloaded', timeout=45_000)
        field = page.locator('#SECRET2FA')
        field.wait_for(state='visible', timeout=15_000)
        field.click()
        page.keyboard.type(seed, delay=15)
        page.locator('#form_secret button[type="submit"]').click()
        output = page.locator('input[placeholder="验证码"]')
        output.wait_for(state='visible', timeout=15_000)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            try:
                return extract_2fa_code(output.input_value())
            except LiveFlowError:
                page.wait_for_timeout(250)
        raise LiveFlowError('TWO_FACTOR_CODE_TIMEOUT')
    finally:
        page.close()


def login(page, context, account: DeliveryAccount, record) -> str:
    page.goto(X_ROOT, wait_until='domcontentloaded', timeout=45_000)
    page.wait_for_timeout(2_000)
    if is_authenticated(page):
        record('LOGIN_SESSION_RESTORED')
        return 'READY'
    text = visible_page_text(page)
    if has_login_limit(page, text):
        raise LiveFlowError('LOGIN_THROTTLED')
    signal = safety_signal(page)
    if signal:
        raise LiveFlowError(signal)

    landing = page.locator('input[name="username"]:visible')
    if landing.count():
        record('LOGIN_IDENTIFIER')
        type_and_submit(page, landing, account.login)

    _, identity = wait_for_any(page, (
        'input[name="username_or_email"]:visible',
        'input[name="challenge_response"]:visible',
        'input[name="password"]:not([inert]):visible',
        'a[data-testid="AppTabBar_Home_Link"]',
    ))
    if is_authenticated(page):
        record('LOGIN_SESSION_RESTORED')
        return 'READY'
    if identity.get_attribute('name') in ('username', 'username_or_email'):
        type_and_submit(page, identity, account.login)
        selector, current = wait_for_any(page, (
            'input[name="challenge_response"]:visible',
            'input[name="password"]:not([inert]):visible',
            'a[data-testid="AppTabBar_Home_Link"]',
        ))
    else:
        selector, current = identity.get_attribute('name'), identity
    if is_authenticated(page):
        record('LOGIN_CONFIRMED')
        return 'READY'
    if selector.startswith('input[name="challenge_response"]'):
        record('LOGIN_KNOWLEDGE_CHECK')
        prompt = current.locator('xpath=ancestor::form').inner_text()
        type_and_submit(page, current, challenge_value(prompt, account))
        page.wait_for_timeout(1_500)
        _, current = wait_for_any(page, (
            'input[name="password"]:not([inert]):visible',
            'input[name="challenge_response"]:visible',
        ))
        if current.get_attribute('name') == 'challenge_response':
            raise LiveFlowError('LOGIN_KNOWLEDGE_CHECK_REJECTED')

    record('LOGIN_PASSWORD')
    type_and_submit(page, current, account.password)
    page.wait_for_timeout(1_500)
    text = visible_page_text(page)
    if has_login_limit(page, text):
        raise LiveFlowError('LOGIN_THROTTLED')
    signal = safety_signal(page)
    if signal:
        raise LiveFlowError(signal)
    body = visible_page_text(page)
    if any(marker in body for marker in PASSWORD_ERROR_MARKERS):
        raise LiveFlowError('LOGIN_PASSWORD_REJECTED')
    if is_authenticated(page):
        record('LOGIN_CONFIRMED')
        return 'READY'

    selector, factor = wait_for_any(page, (
        'input[autocomplete="one-time-code"]:visible',
        'input[name*="code"]:visible',
        'input[name="challenge_response"]:visible',
        'a[data-testid="AppTabBar_Home_Link"]',
    ))
    if is_authenticated(page):
        record('LOGIN_CONFIRMED')
        return 'READY'
    record('TWO_FACTOR_REQUEST')
    code = acquire_2fa_code(context, account.factor)
    record('TWO_FACTOR_CODE_ACQUIRED')
    type_and_submit(page, factor, code)
    try:
        page.locator('a[data-testid="AppTabBar_Home_Link"]').wait_for(timeout=25_000)
    except BrowserTimeout as error:
        raise LiveFlowError('TWO_FACTOR_REJECTED') from error
    record('LOGIN_CONFIRMED')
    return 'READY'


def browse(page, record, cycles: int) -> None:
    home = page.locator('a[data-testid="AppTabBar_Home_Link"]')
    home.wait_for(state='visible', timeout=20_000)
    home.click()
    page.wait_for_timeout(2_000)
    record('BROWSE_STARTED')
    for _ in range(cycles):
        page.mouse.wheel(0, 550)
        page.wait_for_timeout(700)
    explore = page.locator('a[data-testid="AppTabBar_Explore_Link"]')
    if explore.count():
        explore.click()
        page.wait_for_timeout(2_000)
        record('BROWSE_EXPLORE')
        for _ in range(cycles):
            page.mouse.wheel(0, 500)
            page.wait_for_timeout(700)
    record('AUTOMATIC_BROWSING')


def plan_payload(day: int, plan) -> dict:
    return {'day': day, 'window': plan.window, 'minutes': list(plan.minutes),
            'sections': plan.sections, 'searches': plan.searches,
            'follow': plan.follow}


def parse_timestamp(value: str | None):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def scheduled_plan(previous: dict | None, today: date | None = None):
    today = today or datetime.now(timezone.utc).date()
    first_success = previous.get('first_success') if previous else None
    last_browse = previous.get('last_browse') if previous else None
    first_stamp = parse_timestamp(first_success)
    last_stamp = parse_timestamp(last_browse)
    first_date = first_stamp.date() if first_stamp else today
    last_date = last_stamp.date() if last_stamp else None
    day = account_day(first_date, today)
    return day, phase(day), weekly_due(last_date, today)


def run_live(account_file: Path, work: Path, account_index: int = 0,
             channel: str = 'chrome', proxy: str | None = None,
             browse_cycles: int = 2, headless: bool = False) -> dict:
    accounts = load_delivery_accounts(account_file)
    if account_index < 0 or account_index >= len(accounts):
        raise AccountFileError([{'line': 0, 'code': 'ACCOUNT_INDEX_OUT_OF_RANGE'}])
    account = accounts[account_index]
    profile = work / 'profiles' / account.account_id
    profile.mkdir(parents=True, exist_ok=True)
    database = work / 'live-state.sqlite'
    trace = []
    with state_db(database) as db:
        previous = session_state(db, account.account_id)
        if previous and previous['state'] in COOLDOWN_STATES and previous['retry_at']:
            retry_at = parse_timestamp(previous['retry_at'])
            if retry_at and retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=timezone.utc)
            if retry_at and retry_at > datetime.now(timezone.utc):
                return {'status': 'LOGIN_COOLDOWN', 'account_id': account.account_id,
                        'trace': ['LOGIN_COOLDOWN'], 'retry_at': previous['retry_at']}

        day, plan, due = scheduled_plan(previous)
        if (previous and previous['state'] == 'AUTOMATIC_BROWSING'
                and previous['last_browse'] and not due):
            return {'status': 'BROWSE_NOT_DUE', 'account_id': account.account_id,
                    'trace': ['BROWSE_NOT_DUE'], 'plan': plan_payload(day, plan)}

        def record(state: str):
            transition(db, account.account_id, state)
            save_session(db, account.account_id, state, str(profile),
                         login_success=state == 'LOGIN_CONFIRMED',
                         browse_success=state == 'AUTOMATIC_BROWSING')
            trace.append(state)

        record('INITIALIZE')
        launch = {'channel': channel, 'headless': headless,
                  'viewport': {'width': 1280, 'height': 900}}
        selected_proxy = configured_proxy(proxy)
        if selected_proxy:
            launch['proxy'] = {'server': selected_proxy}
        try:
            with sync_playwright() as playwright:
                context = playwright.chromium.launch_persistent_context(profile, **launch)
                try:
                    page = context.pages[0] if context.pages else context.new_page()
                    record('BROWSER_START')
                    login(page, context, account, record)
                    browse(page, record, max(1, browse_cycles))
                    save_session(db, account.account_id, 'AUTOMATIC_BROWSING', str(profile),
                                 browse_success=True)
                    return {'status': 'AUTOMATIC_BROWSING',
                            'account_id': account.account_id, 'trace': trace,
                            'path': page_path(page.url),
                            'plan': plan_payload(day, plan)}
                finally:
                    context.close()
        except LiveFlowError as error:
            retry_at = None
            if error.code in COOLDOWN_STATES:
                retry_at = datetime.now(timezone.utc) + timedelta(hours=1)
            save_session(db, account.account_id, error.code, str(profile),
                         error_code=error.code, retry_at=retry_at)
            trace.append(error.code)
            return {'status': error.code, 'account_id': account.account_id,
                    'trace': trace,
                    **({'retry_at': retry_at.isoformat()} if retry_at else {})}
        except (BrowserError, OSError, RuntimeError) as error:
            code = 'BROWSE_ERROR' if isinstance(error, RuntimeError) else 'BROWSER_ERROR'
            save_session(db, account.account_id, code, str(profile), error_code=code)
            trace.append(code)
            return {'status': code, 'account_id': account.account_id,
                    'trace': trace, 'error_type': type(error).__name__}


def run_live_all(account_file: Path, work: Path, channel: str = 'chrome',
                 proxy: str | None = None, browse_cycles: int = 2) -> dict:
    accounts = load_delivery_accounts(account_file)
    results = []
    for account_index, account in enumerate(accounts):
        try:
            result = run_live(account_file, work, account_index, channel, proxy,
                              browse_cycles)
        except sqlite3.Error as error:
            result = {'status': 'LOCAL_STATE_ERROR',
                      'account_id': account.account_id,
                      'trace': ['LOCAL_STATE_ERROR'],
                      'error_type': type(error).__name__}
        results.append(result)
    automatic = sum(result['status'] == 'AUTOMATIC_BROWSING' for result in results)
    cooldown = sum(result['status'] == 'LOGIN_COOLDOWN' for result in results)
    not_due = sum(result['status'] == 'BROWSE_NOT_DUE' for result in results)
    return {'status': 'MULTI_ACCOUNT_COMPLETE', 'total': len(results),
            'automatic_browsing': automatic, 'cooldown': cooldown,
            'not_due': not_due,
            'failed': len(results) - automatic - cooldown - not_due,
            'results': results}
