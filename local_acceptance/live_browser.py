"""Live X page login, persistent session validation, and finite browser-only browsing."""
import os
import re
import sqlite3
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from DrissionPage.errors import BaseError as BrowserError
from DrissionPage.common import Keys

from accounts_config import (AccountFileError, DeliveryAccount,
                             load_delivery_accounts,
                             load_delivery_accounts_partial)
from browser_runtime import close_browser, launch_browser
from persistence import (browse_slot_completed, clear_gate, gate_state,
                         mark_browse_slot, save_browse_session, save_gate,
                         save_session,
                         session_state, state_db, transition)
from scheduler import account_day, phase, slot_for
from scheduler import target_seconds as scheduled_target_seconds

X_ROOT = 'https://x.com/'
TWO_FACTOR_ROOT = 'https://2fa.fun/'
CLIENT_TZ = timezone(timedelta(hours=8))
LOGIN_ENTRY_SELECTORS = (
    'a[data-testid="loginButton"]',
    'button[data-testid="loginButton"]',
    'a[href*="/i/jf/onboarding/web"][href*="mode=login"]',
    'a[href="/i/flow/login"]',
)
LOGIN_ENTRY_LABELS = ('log in', 'login', '登录', '登录 x')
HOME_SELECTORS = (
    'a[data-testid="AppTabBar_Home_Link"]',
    'a[aria-label="Home"]',
    'a[href="/home"]',
)
LOGIN_LIMIT_MARKERS = ('临时限制你的登录', 'temporarily limited your login')
ACCESS_DENIED_MARKERS = (
    'http error 403', '您未获授权', '访问 x.com 的请求遭到拒绝',
    'access denied', 'request denied',
)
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
BATCH_GATE_KEY = 'login_batch'
BATCH_COOLDOWN_STATES = ('LOGIN_THROTTLED', 'LOGIN_SAFETY_CHALLENGE')
BATCH_STOP_STATES = BATCH_COOLDOWN_STATES + ('LOGIN_COOLDOWN',)
LOGIN_COOLDOWN = timedelta(hours=6)
LOGIN_INPUT_INTERVAL = .035
TWO_FACTOR_MIN_REMAINING_SECONDS = 8
TWO_FACTOR_ATTEMPTS = 2
TWO_FACTOR_ERROR_MARKERS = (
    '验证码无效', '验证码不正确', '代码不正确',
    'invalid verification code', 'incorrect verification code',
    'wrong verification code', 'invalid code', 'incorrect code',
)


class LiveFlowError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def page_path(url: str) -> str:
    parsed = urlsplit(url)
    return parsed.path or '/'


def authenticated_target_url() -> str:
    """Return the same-origin authenticated landing route used after 2FA."""
    parsed = urlsplit(X_ROOT)
    if not parsed.scheme or not parsed.netloc:
        return X_ROOT.rstrip('/') + '/home'
    return f'{parsed.scheme}://{parsed.netloc}/home'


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
    # Windows Internet Settings stores a proxy host:port as an HTTP proxy
    # unless a scheme is explicitly supplied.  Do not guess SOCKS here.
    return 'http://' + configured


def configured_proxy(override: str | None) -> str | None:
    if override is not None:
        return override or None
    # System/environment proxy use is explicit so a stale local SOCKS setting
    # cannot silently change the browser's access environment.
    if os.environ.get('X_AUTO_USE_SYSTEM_PROXY', '').casefold() not in ('1', 'true', 'yes'):
        return None
    return windows_proxy() or os.environ.get('HTTPS_PROXY') or os.environ.get('HTTP_PROXY')


def visible_page_text(page) -> str:
    try:
        text = page.run_js("return document.body ? document.body.innerText : ''")
        return (text or '').casefold()
    except BrowserError:
        try:
            body = page.ele('css:body', timeout=.5)
            return body.text.casefold() if body else ''
        except BrowserError:
            return ''


def _is_visible_element(element) -> bool:
    states = element.states
    return bool(getattr(states, 'is_displayed', False)
                and getattr(states, 'has_rect', False))


def _is_usable_element(element) -> bool:
    states = element.states
    return bool(_is_visible_element(element)
                and getattr(states, 'is_enabled', False))


def visible_elements(page, selector: str):
    selector = selector.replace(':visible', '')
    return [element for element in page.eles(f'css:{selector}', timeout=.1)
            if _is_visible_element(element)]


def has_login_limit(page, text: str | None = None) -> bool:
    text = visible_page_text(page) if text is None else text
    return any(marker.casefold() in text for marker in LOGIN_LIMIT_MARKERS)


def access_denied_signal(page, text: str | None = None) -> str | None:
    text = visible_page_text(page) if text is None else text
    if any(marker.casefold() in text for marker in ACCESS_DENIED_MARKERS):
        return 'LOGIN_ACCESS_DENIED'
    return None


def safety_signal(page) -> str | None:
    """Return a visible safety signal; never suppress or alter the signal."""
    text = visible_page_text(page)
    if any(marker.casefold() in text for marker in SAFETY_CHALLENGE_MARKERS):
        return 'LOGIN_SAFETY_CHALLENGE'
    for selector in SAFETY_CHALLENGE_SELECTORS:
        if visible_elements(page, selector):
            return 'LOGIN_SAFETY_CHALLENGE'
    if '/i/ocf_arkose_challenge' in page.url:
        return 'LOGIN_SAFETY_CHALLENGE'
    return None


def is_authenticated(page) -> bool:
    if page_path(page.url) == '/home':
        # The Jetfuel completion response can navigate to /home before the
        # React navigation tree is painted.  The authenticated cookie plus the
        # protected home route is a stable intermediate success signal.
        if cookie_snapshot(page)['has_authenticated_cookie']:
            return True
        if not visible_elements(page, 'input[name="username"], '
                                'input[name="username_or_email"], '
                                'input[name="password"]'):
            if not access_denied_signal(page):
                return True
        if (not visible_elements(page, 'input[name="username"], '
                                  'input[name="username_or_email"], '
                                  'input[name="password"]')
                and visible_elements(
                    page, 'main, [role="main"], [data-testid="primaryColumn"]')):
            return True
    if visible_elements(page, 'a[data-testid="AppTabBar_Home_Link"]'):
        return True
    if page_path(page.url) != '/home':
        return False
    if access_denied_signal(page):
        return False
    return bool(
        visible_elements(page, 'a[aria-label="Home"]')
        or visible_elements(page, 'a[href="/home"]')
        or 'home / x' in (page.title or '').casefold()
    )


def cookie_snapshot(page) -> dict:
    names = sorted({cookie['name'] for cookie in page.cookies(all_domains=True)})
    return {'cookie_names': names, 'has_guest_token': 'gt' in names,
            'has_authenticated_cookie': 'auth_token' in names,
            'path': page_path(page.url)}


def wait_for_authenticated_page(page, timeout: int = 45_000) -> bool:
    deadline = time.monotonic() + timeout / 1000
    refreshed = False
    while time.monotonic() < deadline:
        if is_authenticated(page):
            return True
        denied = access_denied_signal(page)
        if denied:
            raise LiveFlowError(denied)
        snapshot = cookie_snapshot(page)
        if snapshot['has_authenticated_cookie'] and not refreshed:
            refreshed = True
            if snapshot['path'] != '/home':
                page.get(authenticated_target_url(), timeout=45)
        time.sleep(.25)
    return is_authenticated(page)


def attach_login_network_diagnostics(page, diagnostics: dict) -> None:
    diagnostics.setdefault('network', [])
    # DrissionPage's target filter is response-oriented.  The Jetfuel
    # redirect may still be pending when the form becomes usable, so listen
    # to the tab and filter the small, redacted record while draining.
    page.listen.start()


def drain_login_network_diagnostics(page, diagnostics: dict) -> None:
    events = diagnostics.setdefault('network', [])
    try:
        packets = page.listen.steps(timeout=2, gap=1)
        for item in packets:
            for packet in item if isinstance(item, (list, tuple)) else (item,):
                parsed = urlsplit(packet.url)
                if parsed.hostname not in ('x.com', 'jf.x.com', 'api.x.com'):
                    continue
                if len(events) >= 40:
                    return
                response = getattr(packet, 'response', None)
                events.append({'method': packet.method,
                               'status': getattr(response, 'status', None),
                               'host': parsed.hostname, 'path': parsed.path})
    except BrowserError:
        return


def wait_for_guest_context(page, timeout: int = 15_000) -> dict:
    deadline = time.monotonic() + timeout / 1000
    snapshot = cookie_snapshot(page)
    while time.monotonic() < deadline and not snapshot['has_guest_token']:
        time.sleep(.25)
        snapshot = cookie_snapshot(page)
    return snapshot


def type_field(page, field, value: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise LiveFlowError('LOGIN_FORM_INVALID')
    if not _is_usable_element(field):
        raise LiveFlowError('LOGIN_FORM_INVALID')
    page.actions.move_to(field, duration=.1).click()
    # Element.input() uses Input.insertText for a whole string.  The live
    # Jetfuel form is event-driven, so emit ordinary key events instead.
    field.clear()
    page.actions.type(value, interval=LOGIN_INPUT_INTERVAL)


def throttle_observation(page, diagnostics: dict) -> dict:
    text = visible_page_text(page)
    marker = next((item for item in LOGIN_LIMIT_MARKERS
                   if item.casefold() in text), None)
    snapshot = cookie_snapshot(page)
    return {
        'phase': 'after_submit' if diagnostics.get('submit_count', 0) else 'before_submit',
        'submit_count': diagnostics.get('submit_count', 0),
        'path': snapshot['path'],
        'cookie_names': snapshot['cookie_names'],
        'has_guest_token': snapshot['has_guest_token'],
        'has_authenticated_cookie': snapshot['has_authenticated_cookie'],
        'marker': marker,
    }


def click_continue(page) -> None:
    labels = {'继续', 'continue', '下一步', 'next'}
    for selector in ('css:button', 'css:[role="button"]', 'css:div', 'css:p'):
        candidates = []
        for candidate in page.eles(selector, timeout=.1):
            if not _is_visible_element(candidate):
                continue
            text = (candidate.text or candidate.attr('aria-label') or '')
            normalized = ''.join(text.split()).casefold()
            if normalized in labels:
                candidates.append(candidate)
        for candidate in reversed(candidates):
            page.actions.move_to(candidate, duration=.1).click()
            return
    raise LiveFlowError('LOGIN_FORM_INVALID')


def click_login_entry(page) -> None:
    """Enter the login flow only by clicking the control rendered on x.com."""
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        # A local fixture or the current X landing surface may render the
        # identifier form inline; no click is needed in that case.
        if visible_elements(page, 'input[name="username"]') or visible_elements(
                page, 'input[name="username_or_email"]'):
            return
        for selector in LOGIN_ENTRY_SELECTORS:
            for candidate in visible_elements(page, selector):
                page.actions.move_to(candidate, duration=.1).click()
                return
        for candidate in page.eles('css:a,button', timeout=.1):
            if not _is_visible_element(candidate):
                continue
            label = (candidate.text or '').strip().casefold()
            if label in LOGIN_ENTRY_LABELS:
                page.actions.move_to(candidate, duration=.1).click()
                return
        time.sleep(.25)
    raise LiveFlowError('LOGIN_ENTRY_NOT_FOUND')


def type_and_submit(page, field, value: str) -> None:
    field_name = field.attr('name')
    selector = (f'input[name="{field_name}"]:visible'
                if field_name else None)
    last_error = None
    for attempt in range(3):
        if selector:
            current = visible_elements(page, selector)
            if current:
                field = current[0]
        try:
            type_field(page, field, value)
            form = field.ele('xpath:ancestor::form[1]', timeout=.1)
            if not form:
                raise LiveFlowError('LOGIN_FORM_INVALID')
            buttons = [button for button in form.eles(
                'css:button[type="submit"]', timeout=.1)
                       if _is_usable_element(button)]
            if len(buttons) == 1:
                page.actions.move_to(buttons[0], duration=.1).click()
                return
            click_continue(page)
            return
        except LiveFlowError as error:
            if error.code != 'LOGIN_FORM_INVALID' or attempt == 2:
                raise
            last_error = error
        except BrowserError as error:
            if attempt == 2:
                raise
            last_error = error
        time.sleep(.2)
    if last_error:
        raise last_error
    raise LiveFlowError('LOGIN_FORM_INVALID')


def wait_for_any(page, selectors: tuple[str, ...], timeout: int = 20_000):
    deadline = time.monotonic() + timeout / 1000
    while time.monotonic() < deadline:
        signal = safety_signal(page)
        if signal:
            raise LiveFlowError(signal)
        for selector in selectors:
            elements = visible_elements(page, selector)
            if elements:
                return selector, elements[0]
        text = visible_page_text(page)
        denied = access_denied_signal(page, text)
        if denied:
            raise LiveFlowError(denied)
        if has_login_limit(page, text):
            raise LiveFlowError('LOGIN_THROTTLED')
        time.sleep(.25)
    raise LiveFlowError('LOGIN_STAGE_TIMEOUT')


def acquire_2fa_code(browser, seed: str) -> str:
    page = browser.new_tab(background=False)
    try:
        if not page.get(TWO_FACTOR_ROOT, timeout=45):
            raise LiveFlowError('TWO_FACTOR_CODE_TIMEOUT')
        field = wait_for_any(page, ('#SECRET2FA',), timeout=15_000)[1]
        type_field(page, field, seed)
        button = wait_for_any(page, ('#form_secret button[type="submit"]',),
                              timeout=15_000)[1]
        page.actions.move_to(button, duration=.1).click()
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            outputs = visible_elements(page, 'input[placeholder="验证码"]')
            if outputs:
                try:
                    code = extract_2fa_code(outputs[0].property('value') or '')
                    remaining = otp_remaining_seconds(page)
                    if (remaining is None
                            or remaining >= TWO_FACTOR_MIN_REMAINING_SECONDS):
                        return code
                    time.sleep(max(.5, min(remaining + .5, 3)))
                    continue
                except LiveFlowError:
                    pass
            time.sleep(.25)
        raise LiveFlowError('TWO_FACTOR_CODE_TIMEOUT')
    finally:
        page.close()


def field_prompt(page, field) -> str:
    form = field.ele('xpath:ancestor::form[1]', timeout=.1)
    return form.text if form else visible_page_text(page)


def is_factor_prompt(prompt: str) -> bool:
    lowered = prompt.casefold()
    return any(marker in lowered for marker in (
        'verification code', 'authentication code', 'authenticator',
        'two-factor', '2fa', '验证码', '身份验证代码',
    ))


def two_factor_error(page) -> bool:
    text = visible_page_text(page)
    return any(marker in text for marker in TWO_FACTOR_ERROR_MARKERS)


def otp_remaining_seconds(page) -> int | None:
    timers = visible_elements(page, '.time2fa')
    if not timers:
        return None
    match = re.search(r'\d+', timers[0].text or '')
    return int(match.group()) if match else None


def wait_for_two_factor_result(page, timeout: int = 45_000) -> None:
    deadline = time.monotonic() + timeout / 1000
    refreshed = False
    while time.monotonic() < deadline:
        if is_authenticated(page):
            return
        denied = access_denied_signal(page)
        if denied:
            raise LiveFlowError(denied)
        snapshot = cookie_snapshot(page)
        if snapshot['has_authenticated_cookie'] and not refreshed:
            refreshed = True
            if snapshot['path'] != '/home':
                page.get(authenticated_target_url(), timeout=45)
            continue
        signal = safety_signal(page)
        if signal:
            raise LiveFlowError(signal)
        if has_login_limit(page):
            raise LiveFlowError('LOGIN_THROTTLED')
        if two_factor_error(page):
            raise LiveFlowError('TWO_FACTOR_REJECTED')
        time.sleep(.25)
    raise LiveFlowError('LOGIN_STAGE_TIMEOUT')


def finish_two_factor(page, browser, account: DeliveryAccount, record,
                      factor) -> str:
    for attempt in range(TWO_FACTOR_ATTEMPTS):
        record('TWO_FACTOR_REQUEST' if attempt == 0 else 'TWO_FACTOR_RETRY')
        if attempt:
            # X may replace the OTP input after a rejected/expired code.
            # Never reuse the detached element from the previous render.
            _, factor = wait_for_any(page, (
                'input[autocomplete="one-time-code"]:visible',
                'input[name*="code"]:visible',
                'input[name="challenge_response"]:visible',
            ), timeout=10_000)
        code = acquire_2fa_code(browser, account.factor)
        record('TWO_FACTOR_CODE_ACQUIRED')
        type_and_submit(page, factor, code)
        try:
            wait_for_two_factor_result(page)
        except LiveFlowError as error:
            if (attempt + 1 < TWO_FACTOR_ATTEMPTS
                    and error.code in ('LOGIN_STAGE_TIMEOUT',
                                       'TWO_FACTOR_REJECTED')):
                continue
            if error.code == 'LOGIN_STAGE_TIMEOUT':
                raise LiveFlowError('TWO_FACTOR_REJECTED') from error
            raise
        record('LOGIN_CONFIRMED')
        return 'READY'
    raise LiveFlowError('TWO_FACTOR_REJECTED')


def login(page, browser, account: DeliveryAccount, record,
          diagnostics: dict | None = None) -> str:
    diagnostics = diagnostics if diagnostics is not None else {}
    diagnostics['submit_count'] = 0
    attach_login_network_diagnostics(page, diagnostics)
    if not page.get(X_ROOT, timeout=45):
        denied = access_denied_signal(page)
        if denied:
            raise LiveFlowError(denied)
        raise LiveFlowError('LOGIN_STAGE_TIMEOUT')
    time.sleep(1.5)
    diagnostics['entry_navigation'] = 'x_root_then_click'
    diagnostics['entry'] = cookie_snapshot(page)
    if is_authenticated(page):
        diagnostics['flow'] = 'restored'
        record('LOGIN_SESSION_RESTORED')
        return 'READY'
    if (diagnostics['entry']['has_authenticated_cookie']
            and wait_for_authenticated_page(page)):
        diagnostics['flow'] = 'restored'
        diagnostics['post_login'] = cookie_snapshot(page)
        record('LOGIN_SESSION_RESTORED')
        return 'READY'
    text = visible_page_text(page)
    denied = access_denied_signal(page, text)
    if denied:
        raise LiveFlowError(denied)
    if has_login_limit(page, text):
        raise LiveFlowError('LOGIN_THROTTLED')
    signal = safety_signal(page)
    if signal:
        raise LiveFlowError(signal)

    click_login_entry(page)

    selector, current = wait_for_any(page, (
        'input[name="username_or_email"]:visible',
        'input[name="username"]:visible',
        'input[name="password"]:not([inert]):visible',
        *HOME_SELECTORS,
    ))
    jetfuel_user = visible_elements(page, 'input[name="username_or_email"]')
    jetfuel_password = visible_elements(page, 'input[name="password"]')
    if jetfuel_user and jetfuel_password:
        diagnostics['flow'] = 'jetfuel'
        diagnostics['guest_context'] = wait_for_guest_context(page)
        if not diagnostics['guest_context']['has_guest_token']:
            raise LiveFlowError('LOGIN_STAGE_TIMEOUT')
        record('LOGIN_IDENTIFIER')
        type_field(page, jetfuel_user[0], account.login)
        active_password = visible_elements(
            page, 'input[name="password"]:not([inert])')
        if active_password:
            record('LOGIN_PASSWORD')
            type_field(page, active_password[0], account.password)
            diagnostics['pre_submit'] = cookie_snapshot(page)
            click_continue(page)
            diagnostics['submit_count'] += 1
        else:
            diagnostics['flow'] = 'jetfuel_staged'
            click_continue(page)
            diagnostics['submit_count'] += 1
            selector, current = wait_for_any(page, (
                'input[name="password"]:not([inert]):visible',
                'input[name="challenge_response"]:visible',
                *HOME_SELECTORS,
            ), timeout=30_000)
            if is_authenticated(page):
                diagnostics['post_login'] = cookie_snapshot(page)
                record('LOGIN_CONFIRMED')
                return 'READY'
            if selector.startswith('input[name="challenge_response"]'):
                prompt = field_prompt(page, current)
                if is_factor_prompt(prompt):
                    result = finish_two_factor(page, browser, account, record, current)
                    diagnostics['submit_count'] += 1
                    diagnostics['post_login'] = cookie_snapshot(page)
                    return result
                record('LOGIN_KNOWLEDGE_CHECK')
                type_and_submit(page, current, challenge_value(prompt, account))
                diagnostics['submit_count'] += 1
                selector, current = wait_for_any(page, (
                    'input[name="password"]:not([inert]):visible',
                    'input[name="challenge_response"]:visible',
                ))
                if selector.startswith('input[name="challenge_response"]'):
                    raise LiveFlowError('LOGIN_KNOWLEDGE_CHECK_REJECTED')
            record('LOGIN_PASSWORD')
            type_and_submit(page, current, account.password)
            diagnostics['submit_count'] += 1
        selector, current = wait_for_any(page, (
            'input[autocomplete="one-time-code"]:visible',
            'input[name*="code"]:visible',
            'input[name="challenge_response"]:visible',
            *HOME_SELECTORS,
        ), timeout=30_000)
    else:
        diagnostics['flow'] = 'legacy'
        landing = visible_elements(page, 'input[name="username"]')
        if not landing and selector.startswith('input[name="username"]'):
            landing = [current]
        if landing:
            record('LOGIN_IDENTIFIER')
            type_and_submit(page, landing[0], account.login)
            diagnostics['submit_count'] += 1
            selector, current = wait_for_any(page, (
                'input[name="username_or_email"]:visible',
                'input[name="challenge_response"]:visible',
                'input[name="password"]:not([inert]):visible',
                *HOME_SELECTORS,
            ))
            if is_authenticated(page):
                diagnostics['post_login'] = cookie_snapshot(page)
                record('LOGIN_CONFIRMED')
                return 'READY'
            if selector.startswith('input[name="username_or_email"]'):
                type_and_submit(page, current, account.login)
                diagnostics['submit_count'] += 1
                selector, current = wait_for_any(page, (
                    'input[name="challenge_response"]:visible',
                    'input[name="password"]:not([inert]):visible',
                *HOME_SELECTORS,
                ))
                if is_authenticated(page):
                    diagnostics['post_login'] = cookie_snapshot(page)
                    record('LOGIN_CONFIRMED')
                    return 'READY'
            if selector.startswith('input[name="challenge_response"]'):
                record('LOGIN_KNOWLEDGE_CHECK')
                type_and_submit(page, current,
                                challenge_value(field_prompt(page, current), account))
                diagnostics['submit_count'] += 1
                _, current = wait_for_any(page, (
                    'input[name="password"]:not([inert]):visible',
                    'input[name="challenge_response"]:visible',
                ))
                if current.attr('name') == 'challenge_response':
                    raise LiveFlowError('LOGIN_KNOWLEDGE_CHECK_REJECTED')
            record('LOGIN_PASSWORD')
            type_and_submit(page, current, account.password)
            diagnostics['submit_count'] += 1
            selector, current = wait_for_any(page, (
                'input[autocomplete="one-time-code"]:visible',
                'input[name*="code"]:visible',
                'input[name="challenge_response"]:visible',
                *HOME_SELECTORS,
            ), timeout=30_000)
        elif selector.startswith('input[name="password"]'):
            diagnostics['flow'] = 'legacy_direct_password'
            record('LOGIN_PASSWORD')
            type_and_submit(page, current, account.password)
            diagnostics['submit_count'] += 1
            selector, current = wait_for_any(page, (
                'input[autocomplete="one-time-code"]:visible',
                'input[name*="code"]:visible',
                'input[name="challenge_response"]:visible',
                *HOME_SELECTORS,
            ), timeout=30_000)
        else:
            raise LiveFlowError('LOGIN_FORM_INVALID')

    body = visible_page_text(page)
    if any(marker in body for marker in PASSWORD_ERROR_MARKERS):
        raise LiveFlowError('LOGIN_PASSWORD_REJECTED')
    if is_authenticated(page):
        diagnostics['post_login'] = cookie_snapshot(page)
        record('LOGIN_CONFIRMED')
        return 'READY'
    if current.attr('name') == 'challenge_response':
        prompt = field_prompt(page, current)
        if not is_factor_prompt(prompt):
            record('LOGIN_KNOWLEDGE_CHECK')
            type_and_submit(page, current, challenge_value(prompt, account))
            diagnostics['submit_count'] += 1
            selector, current = wait_for_any(page, (
                'input[autocomplete="one-time-code"]:visible',
                'input[name*="code"]:visible',
                *HOME_SELECTORS,
            ), timeout=30_000)
            if is_authenticated(page):
                diagnostics['post_login'] = cookie_snapshot(page)
                record('LOGIN_CONFIRMED')
                return 'READY'
    result = finish_two_factor(page, browser, account, record, current)
    diagnostics['submit_count'] += 1
    diagnostics['post_login'] = cookie_snapshot(page)
    return result


def browse(page, record, cycles: int, plan=None, account=None,
           target_seconds: int | None = None, clock=None) -> dict:
    clock = clock or time
    started = clock.monotonic()
    deadline = (started + target_seconds
                if target_seconds is not None else None)
    home = wait_for_any(page, HOME_SELECTORS,
                        timeout=20_000)[1]
    page.actions.move_to(home, duration=.1).click()
    clock.sleep(2)
    record('BROWSE_STARTED')
    for _ in range(cycles):
        page.actions.scroll(delta_y=550)
        clock.sleep(.7)
    explore = visible_elements(page, 'a[data-testid="AppTabBar_Explore_Link"]')
    if explore:
        page.actions.move_to(explore[0], duration=.1).click()
        clock.sleep(2)
        record('BROWSE_EXPLORE')
        for _ in range(cycles):
            page.actions.scroll(delta_y=500)
            clock.sleep(.7)
    if plan and plan.searches:
        for index in range(plan.searches):
            fields = visible_elements(page, 'input[data-testid="SearchBox_Search_Input"], '
                                      'input[placeholder*="Search"], input[aria-label*="Search"]')
            if not fields:
                raise RuntimeError('SEARCH_CONTROL_NOT_FOUND')
            query = account.login.lstrip('@') if account else 'x'
            fields[0].input(query, clear=True)
            fields[0].input(Keys.ENTER)
            record('SEARCH_COLLECT')
    if plan and plan.follow:
        following = visible_elements(page, 'button[data-testid*="unfollow"], '
                                      'button[aria-label*="Following"]')
        if not following:
            controls = visible_elements(page, 'button[data-testid*="follow"], '
                                         'button[aria-label*="Follow"]')
            if not controls:
                raise RuntimeError('FOLLOW_CONTROL_NOT_FOUND')
            controls[0].click()
            record('FOLLOW')
    if deadline is not None:
        while True:
            remaining = deadline - clock.monotonic()
            if remaining <= 0:
                break
            page.actions.scroll(delta_y=420)
            clock.sleep(min(15, remaining))
    elapsed = max(0.0, clock.monotonic() - started)
    record('AUTOMATIC_BROWSING')
    return {'started_monotonic': started, 'elapsed_seconds': elapsed,
            'target_seconds': target_seconds}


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


def cooldown_deadline(record: dict) -> datetime | None:
    retry_at = parse_timestamp(record.get('retry_at'))
    updated_at = parse_timestamp(record.get('updated_at'))
    values = [retry_at, updated_at + LOGIN_COOLDOWN if updated_at else None]
    deadlines = [stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
                 for stamp in values if stamp]
    return max(deadlines) if deadlines else None


def scheduled_plan(previous: dict | None, account_id: str | None = None,
                   today: date | None = None, now: datetime | None = None):
    now = now or datetime.now(CLIENT_TZ)
    today = today or now.date()
    first_success = previous.get('first_success') if previous else None
    last_browse = previous.get('last_browse') if previous else None
    first_stamp = parse_timestamp(first_success)
    last_stamp = parse_timestamp(last_browse)
    if first_stamp and first_stamp.tzinfo is None:
        first_stamp = first_stamp.replace(tzinfo=timezone.utc)
    if last_stamp and last_stamp.tzinfo is None:
        last_stamp = last_stamp.replace(tzinfo=timezone.utc)
    first_date = first_stamp.astimezone(CLIENT_TZ).date() if first_stamp else today
    last_date = last_stamp.astimezone(CLIENT_TZ).date() if last_stamp else None
    day = account_day(first_date, today)
    plan = phase(day, account_id=account_id)
    slot = slot_for(day, now.hour)
    return day, plan, slot


def run_live(account_file: Path, work: Path, account_index: int = 0,
             channel: str = 'chrome', proxy: str | None = None,
             browse_cycles: int = 2, headless: bool = False,
             browse_seconds: int | None = None) -> dict:
    accounts = load_delivery_accounts(account_file)
    if account_index < 0 or account_index >= len(accounts):
        raise AccountFileError([{'line': 0, 'code': 'ACCOUNT_INDEX_OUT_OF_RANGE'}])
    account = accounts[account_index]
    profile = work / 'profiles' / account.account_id
    profile.mkdir(parents=True, exist_ok=True)
    database = work / 'live-state.sqlite'
    trace = []
    diagnostics = {}
    with state_db(database) as db:
        gate = gate_state(db, BATCH_GATE_KEY)
        gate_retry = cooldown_deadline(gate) if gate else None
        if gate and gate_retry and gate_retry > datetime.now(timezone.utc):
            return {'status': 'BATCH_COOLDOWN', 'account_id': account.account_id,
                    'trace': ['BATCH_COOLDOWN'],
                    'retry_at': gate_retry.isoformat()}
        if gate:
            clear_gate(db, BATCH_GATE_KEY)
        previous = session_state(db, account.account_id)
        if previous and previous['state'] in COOLDOWN_STATES and previous['retry_at']:
            retry_at = cooldown_deadline(previous)
            if retry_at and retry_at > datetime.now(timezone.utc):
                return {'status': 'LOGIN_COOLDOWN', 'account_id': account.account_id,
                        'trace': ['LOGIN_COOLDOWN'], 'retry_at': retry_at.isoformat()}

        day, plan, slot = scheduled_plan(previous, account.account_id)
        today = datetime.now(CLIENT_TZ).date().isoformat()
        due = not browse_slot_completed(db, account.account_id, today, slot)
        if not due:
            return {'status': 'BROWSE_NOT_DUE', 'account_id': account.account_id,
                    'trace': ['BROWSE_NOT_DUE'], 'plan': plan_payload(day, plan)}

        def record(state: str):
            transition(db, account.account_id, state)
            save_session(db, account.account_id, state, str(profile),
                         login_success=state == 'LOGIN_CONFIRMED',
                         browse_success=state == 'AUTOMATIC_BROWSING')
            trace.append(state)

        record('INITIALIZE')
        selected_proxy = configured_proxy(proxy)
        browser = None
        page = None
        try:
            browser = launch_browser(profile, channel, selected_proxy, headless)
            page = browser.latest_tab
            record('BROWSER_START')
            login(page, browser, account, record, diagnostics)
            target = (browse_seconds if browse_seconds is not None else
                      scheduled_target_seconds(plan, account.account_id, day, slot))
            if target < 0:
                raise ValueError('INVALID_BROWSE_SECONDS')
            browse_started_at = datetime.now(timezone.utc).isoformat()
            browse_result = browse(page, record, max(1, browse_cycles), plan,
                                   account, target,
                                   clock=time)
            browse_ended_at = datetime.now(timezone.utc).isoformat()
            save_browse_session(db, account.account_id, today, slot,
                                browse_started_at, browse_ended_at,
                                browse_result['elapsed_seconds'], target,
                                'COMPLETED' if browse_result['elapsed_seconds'] >= target
                                else 'TOO_SHORT')
            if browse_result['elapsed_seconds'] < target:
                save_session(db, account.account_id, 'BROWSE_TOO_SHORT',
                             str(profile), error_code='BROWSE_TOO_SHORT')
                trace.append('BROWSE_TOO_SHORT')
                return {'status': 'BROWSE_TOO_SHORT',
                        'account_id': account.account_id, 'trace': trace,
                        'plan': plan_payload(day, plan),
                        'elapsed_seconds': browse_result['elapsed_seconds'],
                        'target_seconds': target}
            drain_login_network_diagnostics(page, diagnostics)
            mark_browse_slot(db, account.account_id, today, slot)
            save_session(db, account.account_id, 'AUTOMATIC_BROWSING', str(profile),
                         browse_success=True)
            return {'status': 'AUTOMATIC_BROWSING',
                    'account_id': account.account_id, 'trace': trace,
                    'path': page_path(page.url),
                    'diagnostics': diagnostics,
                    'plan': plan_payload(day, plan),
                    'elapsed_seconds': browse_result['elapsed_seconds'],
                    'target_seconds': target}
        except LiveFlowError as error:
            if page:
                drain_login_network_diagnostics(page, diagnostics)
                diagnostics['final_page'] = {
                    'path': page_path(page.url),
                    'title': (page.title or '')[:120],
                    'cookies': cookie_snapshot(page),
                    'authenticated_signal': is_authenticated(page),
                }
                if error.code == 'LOGIN_THROTTLED':
                    diagnostics['limit_observation'] = throttle_observation(
                        page, diagnostics)
            retry_at = None
            if error.code in COOLDOWN_STATES:
                retry_at = datetime.now(timezone.utc) + LOGIN_COOLDOWN
            if error.code in BATCH_COOLDOWN_STATES:
                save_gate(db, BATCH_GATE_KEY, error.code, retry_at)
            save_session(db, account.account_id, error.code, str(profile),
                         error_code=error.code, retry_at=retry_at)
            trace.append(error.code)
            return {'status': error.code, 'account_id': account.account_id,
                    'trace': trace, 'diagnostics': diagnostics,
                    **({'retry_at': retry_at.isoformat()} if retry_at else {})}
        except (BrowserError, OSError, RuntimeError) as error:
            code = ('BROWSE_ERROR' if 'BROWSER_START' in trace
                    and isinstance(error, RuntimeError) else 'BROWSER_ERROR')
            save_session(db, account.account_id, code, str(profile), error_code=code)
            trace.append(code)
            return {'status': code, 'account_id': account.account_id,
                    'trace': trace, 'error_type': type(error).__name__}
        finally:
            if browser:
                close_browser(browser)


def run_live_all(account_file: Path, work: Path, channel: str = 'chrome',
                 proxy: str | None = None, browse_cycles: int = 2,
                 inter_account_delay: int = 30,
                 browse_seconds: int | None = None) -> dict:
    accounts, account_issues = load_delivery_accounts_partial(account_file)
    if not accounts and account_issues:
        return multi_account_result([
            {'status': 'ACCOUNT_INVALID', 'line': issue.get('line'),
             'error_code': issue.get('code'), 'trace': ['ACCOUNT_INVALID']}
            for issue in account_issues
        ])
    work.mkdir(parents=True, exist_ok=True)
    results = [
        {'status': 'ACCOUNT_INVALID', 'line': issue.get('line'),
         'error_code': issue.get('code'), 'trace': ['ACCOUNT_INVALID']}
        for issue in account_issues
    ]
    database = work / 'live-state.sqlite'
    with state_db(database) as db:
        gate = gate_state(db, BATCH_GATE_KEY)
        retry_at = cooldown_deadline(gate) if gate else None
        if gate and retry_at and retry_at > datetime.now(timezone.utc):
            results = [
                {'status': 'BATCH_COOLDOWN', 'account_id': account.account_id,
                 'trace': ['BATCH_COOLDOWN'], 'retry_at': retry_at.isoformat()}
                for account in accounts
            ]
            return multi_account_result(results)
        if gate:
            clear_gate(db, BATCH_GATE_KEY)

    for account_index, account in enumerate(accounts):
        try:
            if browse_seconds is None:
                result = run_live(account_file, work, account_index, channel,
                                  proxy, browse_cycles)
            else:
                result = run_live(account_file, work, account_index, channel,
                                  proxy, browse_cycles, False, browse_seconds)
        except sqlite3.Error as error:
            result = {'status': 'LOCAL_STATE_ERROR',
                      'account_id': account.account_id,
                      'trace': ['LOCAL_STATE_ERROR'],
                      'error_type': type(error).__name__}
        results.append(result)
        if result['status'] in BATCH_STOP_STATES:
            retry_at = parse_timestamp(result.get('retry_at'))
            if not retry_at:
                retry_at = datetime.now(timezone.utc) + LOGIN_COOLDOWN
            with state_db(database) as db:
                save_gate(db, BATCH_GATE_KEY, result['status'], retry_at)
            for deferred in accounts[account_index + 1:]:
                results.append({
                    'status': 'BATCH_DEFERRED',
                    'account_id': deferred.account_id,
                    'trace': ['BATCH_DEFERRED'],
                    'retry_at': retry_at.isoformat(),
                })
            break
        if inter_account_delay > 0 and account_index + 1 < len(accounts):
            time.sleep(inter_account_delay)
    return multi_account_result(results)


def multi_account_result(results: list[dict]) -> dict:
    automatic = sum(result['status'] == 'AUTOMATIC_BROWSING' for result in results)
    cooldown = sum(result['status'] == 'LOGIN_COOLDOWN' for result in results)
    not_due = sum(result['status'] == 'BROWSE_NOT_DUE' for result in results)
    deferred = sum(result['status'] == 'BATCH_DEFERRED' for result in results)
    batch_cooldown = sum(result['status'] == 'BATCH_COOLDOWN' for result in results)
    invalid = sum(result['status'] == 'ACCOUNT_INVALID' for result in results)
    return {'status': 'MULTI_ACCOUNT_COMPLETE', 'total': len(results),
            'automatic_browsing': automatic, 'cooldown': cooldown,
            'not_due': not_due, 'deferred': deferred,
            'batch_cooldown': batch_cooldown, 'account_invalid': invalid,
            'failed': len(results) - automatic - cooldown - not_due
                      - deferred - batch_cooldown - invalid,
            'results': results}
