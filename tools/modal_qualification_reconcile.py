"""Read-only qualification reconciliation and historical capacity assessment."""
from datetime import datetime, timezone
from decimal import Decimal
import json
import sys
from modal_vm_qualification import SNAPSHOT, ATTEMPT, RESULT, VOLUME

SANDBOX_ID = 'sb-01M8YZ26YSB3P1NAH7MBQWM04X'
ROOT_IMAGE = 'im-vLxIQm8xp7TDwbfF7rCtOd'
OBSERVED = (388140654592, 67436888064, 8)
START = datetime(2026, 12, 3, 22, tzinfo=timezone.utc)
END = datetime(2026, 12, 3, 23, tzinfo=timezone.utc)


def assess(free_bytes, memory_bytes, cpus):
    if any(type(v) is not int or v <= 0 for v in (free_bytes, memory_bytes, cpus)):
        raise ValueError('invalid observed resources')
    return {
        'original_qualification': free_bytes >= 400_000_000_000 and memory_bytes >= 64 * 1024**3 and cpus >= 16,
        'existing_project_experimental_fresh_storage': free_bytes >= 300 * 1024**3,
        'existing_project_experimental_resume_storage': free_bytes >= 80 * 1024**3,
        'existing_project_experimental_memory_minimum': memory_bytes >= 16 * 1024**3,
        'existing_two_job_parallelism_fits_visible_cpu_count': cpus >= 2,
        'full_resume_and_compile_admitted': False,
    }


def match_cost(rows):
    matches = [r.cost for r in rows if r.object_id == SANDBOX_ID]
    if not matches:
        return None
    if any(type(v) is not Decimal or not v.is_finite() or v < 0 for v in matches):
        raise ValueError('invalid object billing cost')
    return sum(matches, Decimal(0))


def reconcile(modal):
    workspace = modal.Workspace.from_context()
    workspace.hydrate()
    if workspace.name != 'seanemcee':
        raise ValueError('workspace mismatch')
    volume = modal.Volume.from_name(VOLUME, environment_name='main', create_if_missing=False)
    marker = json.loads(b''.join(volume.read_file(ATTEMPT.lstrip('/'))))
    if marker != {'root': ROOT_IMAGE, 'source': SNAPSHOT, 'timeout': 300}:
        raise ValueError('attempt marker mismatch')
    print('QUALIFICATION_ATTEMPT_MARKER_PRESERVED', flush=True)
    try:
        result = b''.join(volume.read_file(RESULT.lstrip('/')))
    except FileNotFoundError:
        print('QUALIFICATION_RESULT_ABSENT_AS_EXPECTED', flush=True)
    else:
        raise ValueError('unexpected result marker; investigate without changing it')
    sandbox = modal.Sandbox.from_id(SANDBOX_ID)
    if sandbox.object_id != SANDBOX_ID or sandbox.poll() is None:
        raise ValueError('termination not corroborated')
    print('QUALIFICATION_TERMINATION_CORROBORATED', flush=True)
    summary = workspace.billing.summary(cycle='2026-12')
    if any(type(v) is not Decimal or not v.is_finite() for v in (summary.metered_cost, summary.billed_cost)):
        raise ValueError('invalid billing summary')
    print('CYCLE_BILLED_NONPOSITIVE=' + str(summary.billed_cost <= 0).upper())
    print('CYCLE_METERED_BELOW_30=' + str(0 <= summary.metered_cost < 30).upper())
    if datetime.now(timezone.utc) >= END:
        cost = match_cost(workspace.billing.report(start=START, end=END, resolution='h'))
        print('QUALIFICATION_COST_RECORD=' + ('NOT_YET_AVAILABLE' if cost is None else 'AT_MOST_1' if cost <= 1 else 'EXCEEDS_1'))
    else:
        print('QUALIFICATION_COST_RECORD=HOUR_NOT_CLOSED')
    print('HISTORICAL_CAPACITY=' + json.dumps(assess(*OBSERVED), sort_keys=True))
    print('NO_NEW_ALLOCATION; NO_COMPILE_ADMISSION')


def selftest():
    from types import SimpleNamespace as N
    a = assess(*OBSERVED)
    assert not a['original_qualification'] and not a['full_resume_and_compile_admitted']
    assert all(v for k, v in a.items() if k not in ('original_qualification', 'full_resume_and_compile_admitted'))
    assert not assess(80 * 1024**3 - 1, 16 * 1024**3 - 1, 1)['existing_project_experimental_resume_storage']
    assert match_cost([]) is None
    assert match_cost([N(object_id='other', cost=Decimal('5'))]) is None
    assert match_cost([N(object_id=SANDBOX_ID, cost=Decimal('0.01')), N(object_id=SANDBOX_ID, cost=Decimal('0.02'))]) == Decimal('0.03')
    for bad in (Decimal('NaN'), Decimal('-1'), 1):
        try:
            match_cost([N(object_id=SANDBOX_ID, cost=bad)])
        except ValueError:
            pass
        else:
            raise AssertionError('invalid cost accepted')
    print('PASS: reconciliation arithmetic and historical capacity fixtures; no provider calls')


if __name__ == '__main__':
    if sys.argv[1:] == ['--selftest']:
        selftest()
    elif sys.argv[1:] == ['--inspect']:
        import modal
        reconcile(modal)
    else:
        raise SystemExit('read-only reconciliation only')
