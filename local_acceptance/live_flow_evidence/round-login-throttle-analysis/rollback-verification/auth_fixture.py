"""Synthetic authentication transitions; never requests credentials."""
from browser_executor import FIXTURE_LOGIN, FIXTURE_PASSWORD, click


def validate_session(page, record, scenario):
    if not page.locator('#identity').is_visible():
        record('LOGIN')
        click(page, '#fixture-login')
        page.keyboard.type(FIXTURE_LOGIN)
        if scenario != 'invalid-form':
            click(page, '#fixture-password')
            page.keyboard.type(FIXTURE_PASSWORD)
        click(page, '#login')
        page.locator('#login-error:visible, #blocked:visible, #factor:visible').wait_for()
        error = page.locator('#login-error')
        if error.is_visible():
            status = error.inner_text()
            if status not in {'LOGIN_FORM_INVALID', 'LOGIN_REJECTED', 'LOGIN_RETRYABLE'}:
                status = 'PAUSED_REVIEW'
            record(status)
            return status
        if page.locator('#blocked').is_visible():
            record('PAUSED_REVIEW')
            return 'PAUSED_REVIEW'
        record('TOTP_FIXTURE')
        click(page, '#factor')
        record('EMAIL_VERIFICATION_FIXTURE')
        click(page, '#mail')
    identity = page.locator('#identity')
    if not identity.is_visible() or identity.inner_text() != 'FIXTURE_ACCOUNT':
        record('PAUSED_REVIEW')
        return 'PAUSED_REVIEW'
    return 'READY'
