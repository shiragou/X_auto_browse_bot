"""Browser-side fixture actions, with explicit recovery from unknown results."""
from DrissionPage.common import Keys

from browser_executor import click, visible, wait_visible
from persistence import action_state, begin_action, confirm_action


def run_tasks(page, plan, record, db, action_key, scenario):
    record('BROWSE')
    for section in ('A', 'B') if plan.sections else ('A',):
        click(page, '#section-' + section.lower())
        if page.ele('#section').text != section:
            raise RuntimeError('FIXTURE_SECTION_MISMATCH')
        click(page, '#feed')
        page.scroll.down(100)
    results = []
    for index in range(plan.searches):
        record('SEARCH_COLLECT')
        query = f'fixture query {index + 1}'
        click(page, '#query')
        field = page.ele('#query')
        field.input(query, clear=True)
        field.input(Keys.ENTER)
        result = wait_visible(page, '#result')
        text = result.text
        if text != 'FIXTURE_RESULT: ' + query:
            raise RuntimeError('FIXTURE_SEARCH_MISMATCH')
        results.append(text)
    if not plan.follow:
        return 'COMPLETE', results
    record('FOLLOW')
    already_followed = bool(visible(page, '#following'))
    if already_followed:
        begin_action(db, action_key)
        confirm_action(db, action_key)
    elif action_state(db, action_key) or not begin_action(db, action_key):
        record('PENDING_RECONCILIATION')
        return 'PENDING_RECONCILIATION', results
    else:
        click(page, '#follow')
        if scenario == 'interrupt':
            record('PENDING_RECONCILIATION')
            return 'PENDING_RECONCILIATION', results
        wait_visible(page, '#following')
        confirm_action(db, action_key)
    return 'COMPLETE', results
