"""Synthetic authentication transitions; never requests credentials."""
from browser_executor import (FIXTURE_LOGIN, FIXTURE_PASSWORD, click, visible,
                              wait_visible)


def validate_session(page, record, scenario):
    if not visible(page, '#identity'):
        record('LOGIN')
        click(page, '#fixture-login')
        page.ele('#fixture-login').input(FIXTURE_LOGIN, clear=True)
        if scenario != 'invalid-form':
            click(page, '#fixture-password')
            page.ele('#fixture-password').input(FIXTURE_PASSWORD, clear=True)
        click(page, '#login')
        wait_visible(page, ('#login-error', '#blocked', '#factor'))
        error = visible(page, '#login-error')
        if error:
            status = error.text
            if status not in {'LOGIN_FORM_INVALID', 'LOGIN_REJECTED', 'LOGIN_RETRYABLE'}:
                status = 'PAUSED_REVIEW'
            record(status)
            return status
        if visible(page, '#blocked'):
            record('PAUSED_REVIEW')
            return 'PAUSED_REVIEW'
        record('TOTP_FIXTURE')
        click(page, '#factor')
        record('EMAIL_VERIFICATION_FIXTURE')
        click(page, '#mail')
    identity = visible(page, '#identity')
    if not identity or identity.text != 'FIXTURE_ACCOUNT':
        record('PAUSED_REVIEW')
        return 'PAUSED_REVIEW'
    return 'READY'
