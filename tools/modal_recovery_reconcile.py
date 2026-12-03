"""Read-only reconciliation of both consumed December 3 attempts.

Never allocate, terminate, write, remove or change existing resources.
Unclosed billing hours and absent object rows remain unverified.
"""
from datetime import datetime, timezone
from decimal import Decimal
import inspect
import json
import subprocess
import sys

from modal_existing_input_evidence import MANIFEST, CAP, pins, read_bounded
from modal_vm_qualification import ATTEMPT, RESULT, SNAPSHOT, VOLUME
from modal_qualification_reconcile import ROOT_IMAGE, SANDBOX_ID
from modal_recovery_once import PREFIX

RECOVERY_ID = 'sb-01M8Z24KQVMH4E6C648EPR4STS'
START = datetime(2026,12,3,22,tzinfo=timezone.utc)
FIRST_END = datetime(2026,12,3,23,tzinfo=timezone.utc)
RECOVERY_END = datetime(2026,12,4,0,tzinfo=timezone.utc)


def cost_for(rows, object_id):
    matches = [r.cost for r in rows if r.object_id == object_id]
    if not matches:
        return None
    if any(type(v) is not Decimal or not v.is_finite() or v < 0 for v in matches):
        raise ValueError('invalid object charge')
    return sum(matches, Decimal(0))


def absent(volume, path, not_found):
    try:
        read_bounded(volume,path,4096)
    except (FileNotFoundError,not_found):
        return
    raise ValueError('unexpected persisted object: '+path)


def inspect_live(modal):
    from modal.exception import NotFoundError
    workspace=modal.Workspace.from_context()
    workspace.hydrate()
    if workspace.name!='seanemcee':
        raise ValueError('workspace identity mismatch')
    if [e.name for e in modal.Environment.objects.list()]!=['main']:
        raise ValueError('environment scope changed')
    if [v.name for v in modal.Volume.objects.list(environment_name='main')]!=[VOLUME]:
        raise ValueError('volume scope changed')
    containers=json.loads(subprocess.check_output(['modal','container','list','--env','main','--json'],text=True,timeout=30))
    if containers!=[] or list(modal.Sandbox.list()):
        raise ValueError('active resource inventory not empty')
    print('NO_ACTIVE_CONTAINERS_OR_SANDBOXES',flush=True)
    volume=modal.Volume.from_name(VOLUME,environment_name='main',create_if_missing=False)
    first=json.loads(read_bounded(volume,ATTEMPT.lstrip('/'),4096))
    second=json.loads(read_bounded(volume,PREFIX+'attempt.json',4096))
    if first!={'root':ROOT_IMAGE,'source':SNAPSHOT,'timeout':300}:
        raise ValueError('original attempt marker mismatch')
    expected={'scope':'two sequential small fixture VMs; no compilation',
              'root':ROOT_IMAGE,'snapshot':SNAPSHOT,'max_vms':2,
              'timeout_each':300,'max_credit_usd':'1','write_cap':262144,
              'run':'47222970516'}
    if second!=expected:
        raise ValueError('recovery attempt marker mismatch')
    print('BOTH_CONSUMED_ATTEMPT_MARKERS_PRESERVED',flush=True)
    for path in (RESULT.lstrip('/'),PREFIX+'fixture.tar',PREFIX+'result.json'):
        absent(volume,path,NotFoundError)
    print('NO_QUALIFICATION_OR_RECOVERY_SUCCESS_RECEIPTS; NO_FIXTURE_PUBLICATION',flush=True)
    for label,ident in (('ORIGINAL',SANDBOX_ID),('RECOVERY',RECOVERY_ID)):
        sandbox=modal.Sandbox.from_id(ident)
        if sandbox.object_id!=ident or sandbox.poll() is None:
            raise ValueError('termination not corroborated')
        print(label+'_TERMINATION_CORROBORATED',flush=True)
    pins(read_bounded(volume,MANIFEST,CAP))
    if modal.Image.from_id(SNAPSHOT).object_id!=SNAPSHOT:
        raise ValueError('snapshot identity mismatch')
    print('ORIGINAL_MANIFEST_AND_SNAPSHOT_IDENTITY_PRESERVED',flush=True)
    summary=workspace.billing.summary(cycle='2026-12')
    metered,billed=summary.metered_cost,summary.billed_cost
    if any(type(v) is not Decimal or not v.is_finite() for v in (metered,billed)) or metered<0:
        raise ValueError('invalid workspace billing summary')
    print('CYCLE_METERED_USD='+str(metered),flush=True)
    print('CYCLE_BILLED_USD='+str(billed),flush=True)
    print('CYCLE_GROSS_BELOW_30='+str(metered<30).upper(),flush=True)
    print('CYCLE_NET_NONPOSITIVE='+str(billed<=0).upper(),flush=True)
    params=inspect.signature(workspace.billing.report).parameters
    if not {'start','end','resolution'}.issubset(params):
        raise ValueError('billing report signature changed')
    now=datetime.now(timezone.utc)
    for label,ident,end in (('ORIGINAL',SANDBOX_ID,FIRST_END),('RECOVERY',RECOVERY_ID,RECOVERY_END)):
        if now<end:
            print(label+'_OBJECT_COST=HOUR_NOT_CLOSED',flush=True)
            continue
        rows=workspace.billing.report(start=START,end=end,resolution='h')
        cost=cost_for(rows,ident)
        print(label+'_OBJECT_COST_USD='+('NOT_YET_AVAILABLE' if cost is None else str(cost)),flush=True)
    print('READ_ONLY_RECONCILIATION_COMPLETE; NO_NEW_ALLOCATION; NO_COMPILE_ADMISSION',flush=True)


if __name__=='__main__':
    if sys.argv[1:]!=['--inspect']:
        raise SystemExit('read-only inspection only')
    import modal
    inspect_live(modal)
