"""Single authorized qualification admission; no image builds or retries."""
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
import subprocess
import sys
from urllib.parse import urlsplit

ROOT_IMAGE = 'im-vLxIQm8xp7TDwbfF7rCtOd'
CPU_KEY = 'cpu_hour_cost_sandbox'
RAM_KEY = 'mem_gib_hour_cost_sandbox'
OWNER_EVIDENCE_UNTIL = datetime(2026, 12, 4, 0, 0, tzinfo=timezone.utc)


def rates_per_second(rates):
    values = [rates.get(k) for k in (CPU_KEY, RAM_KEY)]
    if any(type(v) is not Decimal or not v.is_finite() or v <= 0 for v in values):
        raise ValueError('missing authenticated Sandbox hourly rates')
    return (max(values[0] / Decimal(3600), Decimal('0.00003942')),
            max(values[1] / Decimal(3600), Decimal('0.00000667')))


def owner_scope(now, url, containers):
    if not datetime(2026, 12, 3, 21, 51, tzinfo=timezone.utc) <= now < OWNER_EVIDENCE_UNTIL:
        raise ValueError('owner scope evidence outside reviewed window')
    parts = urlsplit(url)
    if parts.scheme != 'https' or parts.netloc != 'modal.com' or not parts.path.startswith('/apps/seanemcee/main/ap-'):
        raise ValueError('workspace identity mismatch')
    if containers != []:
        raise ValueError('active or unknown container inventory')


def check_event(env):
    required = {'GITHUB_ACTIONS':'true', 'GITHUB_REPOSITORY':'SeanEmcee/SeanEmcee-Andarium-Red',
                'GITHUB_REF':'refs/heads/build/modal-android17-readiness',
                'GITHUB_EVENT_NAME':'push', 'GITHUB_RUN_ATTEMPT':'1'}
    if any(env.get(k) != v for k,v in required.items()):
        raise ValueError('not the authorized first workflow attempt')


def launch():
    check_event(os.environ)
    import modal
    from modal_vm_qualification import inspect_provider, qualify_after_review
    app = inspect_provider(modal)
    raw = subprocess.check_output(['modal','container','list','--env','main','--json'], timeout=30, text=True)
    owner_scope(datetime.now(timezone.utc), app.get_dashboard_url(), json.loads(raw))
    workspace = modal.Workspace.from_context()
    summary = workspace.billing.summary()
    cpu, ram = rates_per_second(workspace.billing.rates())
    # Conservative: treat every dollar of gross metered cost as already
    # consuming the plan's $30 allowance confirmed in owner screenshots.
    remaining = Decimal('30') - summary.metered_cost
    print('QUALIFICATION_OWNER_SCOPE_AND_RATE_UNITS_PASS', flush=True)
    qualify_after_review(modal, root_id=ROOT_IMAGE, cpu_rate=cpu, ram_rate=ram,
                         eligible_remaining=remaining, reviewed_scope='verified-all-gates')


def selftest():
    d = Decimal
    now = datetime(2026,12,3,22,0,tzinfo=timezone.utc)
    url = 'https://modal.com/apps/seanemcee/main/ap-example'
    owner_scope(now,url,[])
    rates = {CPU_KEY:d('0.141912'), RAM_KEY:d('0.024012')}
    assert rates_per_second(rates) == (d('0.00003942'),d('0.00000667'))
    assert rates_per_second({CPU_KEY:d('0.01'),RAM_KEY:d('0.01')}) == (d('0.00003942'),d('0.00000667'))
    assert rates_per_second({CPU_KEY:d('0.36'),RAM_KEY:d('0.036')}) == (d('0.0001'),d('0.00001'))
    for bad in ({}, {CPU_KEY:d('NaN'), RAM_KEY:d('1')}, {CPU_KEY:d('1'), RAM_KEY:d('0')}, {CPU_KEY:1,RAM_KEY:d('1')}):
        try: rates_per_second(bad)
        except ValueError: pass
        else: raise AssertionError('bad rates accepted')
    for args in ((OWNER_EVIDENCE_UNTIL,url,[]),(now,url.replace('seanemcee','other'),[]),(now,url,[{}]),(now,url,{})):
        try: owner_scope(*args)
        except ValueError: pass
        else: raise AssertionError('bad scope accepted')
    env = {'GITHUB_ACTIONS':'true','GITHUB_REPOSITORY':'SeanEmcee/SeanEmcee-Andarium-Red','GITHUB_REF':'refs/heads/build/modal-android17-readiness','GITHUB_EVENT_NAME':'push','GITHUB_RUN_ATTEMPT':'1'}
    check_event(env)
    for key in env:
        try: check_event(env | {key:'wrong'})
        except ValueError: pass
        else: raise AssertionError('bad event accepted')
    print('PASS: 18 admission cases; no provider calls')


if __name__ == '__main__':
    if sys.argv[1:] == ['--selftest']:
        selftest()
    elif sys.argv[1:] == ['--qualify']:
        launch()
    else:
        raise SystemExit('unsupported command; no allocation')
