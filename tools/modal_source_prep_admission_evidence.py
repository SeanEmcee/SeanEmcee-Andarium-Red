"""Read-only evidence for the newly authorized source-preparation phase.

Never allocate, build an Image, mount a Volume, change settings, or write
provider resources. Cost breakdown is not proof of remaining egress bytes.
"""
from decimal import Decimal
import inspect
import json
import re
import subprocess

from modal_qualification_admission import rates_per_second
from modal_vm_qualification import inspect_provider


def numeric_fields(label, values):
    if not isinstance(values, dict):
        raise ValueError('unknown billing mapping schema')
    for key,value in sorted(values.items()):
        if not isinstance(key,str) or not re.fullmatch(r'[A-Za-z0-9_. /()-]{1,100}',key):
            raise ValueError('unreviewed billing field')
        if type(value) is not Decimal or not value.is_finite():
            raise ValueError('invalid billing value')
        print(label+' '+key+'='+str(value),flush=True)


def inspect_only():
    import modal
    import importlib.metadata
    if importlib.metadata.version('modal')!='1.6.4':
        raise ValueError('SDK version drift')
    w=modal.Workspace.from_context()
    w.hydrate()
    if w.name!='seanemcee':
        raise ValueError('workspace mismatch')
    containers=json.loads(subprocess.check_output(
        ['modal','container','list','--env','main','--json'],text=True,timeout=30))
    if containers!=[]:
        raise ValueError('active containers')
    inspect_provider(modal)
    summary=w.billing.summary(cycle='2026-12')
    for name in ('metered_cost','billed_cost'):
        value=getattr(summary,name)
        if type(value) is not Decimal or not value.is_finite():
            raise ValueError('invalid billing evidence')
        print(name.upper()+'_USD='+str(value),flush=True)
    numeric_fields('METERED_RESOURCE_USD',summary.metered_cost_breakdown)
    numeric_fields('ADJUSTMENT_USD',summary.adjustments)
    # CLI JSON may contain usage/allowance quantities in addition to USD.
    # Print only finite numeric leaf fields with explicitly relevant keys.
    raw=subprocess.check_output(['modal','billing','summary','--for','2026-12','--json'],timeout=30)
    if len(raw)>262144:
        raise ValueError('billing JSON exceeds bound')
    obj=json.loads(raw,parse_float=Decimal)
    def walk(v,path=()):
        if len(path)>8:
            raise ValueError('billing JSON too deep')
        if isinstance(v,dict):
            for k,item in v.items():
                if isinstance(k,str) and re.fullmatch(r'[A-Za-z0-9_. /()-]{1,100}',k):
                    walk(item,path+(k,))
        elif type(v) in (int,Decimal) and Decimal(v).is_finite():
            key='/'.join(path)
            if re.search(r'egress|allowance|storage|volume|credit',key,re.I):
                print('BILLING_QUANTITY_FIELD '+key+'='+str(v),flush=True)
    walk(obj)
    cpu,ram=rates_per_second(w.billing.rates())
    ceiling=1800*(8*cpu+64*ram)
    gross=max(summary.metered_cost,Decimal('1.61507752'))
    print('SOURCE_PREP_30_MIN_COMPUTE_CEILING_USD='+str(ceiling),flush=True)
    print('CONSERVATIVE_GROSS_WITH_FOUR_PRIOR_RESERVES_AND_NEW_AUTH='+str(gross+Decimal(7)),flush=True)
    if ceiling>Decimal('1.50') or gross+Decimal(7)>30 or summary.billed_cost>0:
        raise ValueError('budget gate failed')
    print('COMPUTE_ARITHMETIC_PASS_NOT_LAUNCH_ADMISSION')
    # Read-only qualification uses a separate $1 cap and 300-second limit.
    # This calculation does not authorize a create or prove current capacity.
    probe=300*(8*cpu+64*ram)
    if probe>Decimal('0.50') or gross+Decimal(7)+probe>Decimal(30):
        raise ValueError('five-minute read-only qualification reserve unavailable')
    print('READ_ONLY_300S_COMPUTE_RESERVE_USD='+str(probe),flush=True)
    print('READ_ONLY_PROBE_BUDGET_ARITHMETIC_PASS_NOT_ADMISSION',flush=True)
    for method,keys in (
        ('snapshot_directory',('path','timeout','ttl')),
        ('mount_image',('path','image')),
        ('create',('timeout','cpu','memory','runtime','block_network','outbound_domain_allowlist')),
        ('exec',('timeout','text'))):
        params=inspect.signature(getattr(modal.Sandbox,method)).parameters
        for key in keys:
            print('SDK_'+method.upper()+'_'+key.upper()+'='+str(key in params).upper())
    # Fresh observations only. No large payload reads, recursive listing,
    # internal RPC guesses or conversion of discounted dollars into bytes.
    from datetime import datetime, timezone
    from modal_existing_input_evidence import read_bounded
    from modal_next_preparation_admission import verify_prior_attempts
    from modal_vm_qualification import VOLUME
    from modal_compact_provider import compute_reserve
    from modal_prepare_once import check_reservation
    vol=modal.Volume.from_name(VOLUME,environment_name='main',create_if_missing=False)
    vol.hydrate()
    verify_prior_attempts(lambda key,cap:read_bounded(vol,key,cap),
                          lambda vm:modal.Sandbox.from_id(vm).poll())
    print('BOTH_PRIOR_TERMINATIONS_CURRENTLY_VERIFIED',flush=True)
    from modal_authenticated_recovery import READONLY_VM
    from modal_prepare_once import absent,bill
    from modal_checkpoint_transport import prefix
    from modal_writable_runtime_retry import FAILED_VM,FAILED_GEN,CONSUMED_GEN,GEN,spend,plan_for
    for vm in (READONLY_VM,FAILED_VM):
        handle=modal.Sandbox.from_id(vm)
        if handle.object_id!=vm or type(handle.poll()) is not int:
            raise ValueError('prior runtime qualification termination not verified')
    absent(vol,prefix(FAILED_GEN))
    absent(vol,prefix(CONSUMED_GEN))
    absent(vol,prefix(GEN))
    print('BOTH_RUNTIME_QUALIFICATIONS_TERMINATED; FAILED_CONSUMED_AND_NEW_SCOPES_ABSENT',flush=True)
    initial=bill(w)
    spend(w,initial,probe)
    plan=plan_for(156873680487,10737419)
    print('WRITABLE_RETRY_HISTORICAL_CAPACITY_ARITHMETIC_ONLY STORAGE_RESERVE_BYTES='+str(plan.remote_bytes)+' TRANSFER_RESERVE_BYTES='+str(plan.transfer_reserve),flush=True)
    print('WRITABLE_RETRY_BUDGET_PASS_NOT_LAUNCH_ADMISSION',flush=True)
    print('COMPACT_COMBINED_RESERVATION_CHECK_START',flush=True)
    reserve=compute_reserve(w.billing.rates())
    check_reservation(w,summary.metered_cost,reserve)
    print('COMPACT_COMBINED_RESERVATION_CHECK_PASS USD='+str(reserve),flush=True)
    # Volume list reports token-visible resource metadata, not a guarantee
    # of complete workspace billing/storage quota. Only emit relevant
    # field names and finite values, never handles, tokens or arbitrary rows.
    raw=subprocess.check_output(['modal','volume','list','--env','main','--json'],timeout=30)
    if len(raw)>262144:
        raise ValueError('volume inventory JSON exceeds bound')
    rows=json.loads(raw,parse_float=Decimal)
    if not isinstance(rows,list) or len(rows)!=1 or not isinstance(rows[0],dict):
        raise ValueError('unexpected visible volume inventory')
    row=rows[0]
    for key,value in sorted(row.items()):
        if isinstance(key,str) and re.fullmatch(r'[A-Za-z0-9_. /()-]{1,100}',key) and re.search(r'size|bytes|storage|usage',key,re.I):
            if type(value) in (int,Decimal) and Decimal(value).is_finite():
                print('VOLUME_NUMERIC_FIELD '+key+'='+str(value),flush=True)
            elif isinstance(value,str) and re.fullmatch(r'[0-9., ]+(?:B|KB|MB|GB|TB|KiB|MiB|GiB|TiB)',value):
                print('VOLUME_DISPLAY_FIELD '+key+'='+value,flush=True)
            else:
                print('VOLUME_CAPACITY_FIELD_UNQUALIFIED '+key,flush=True)
    print('VOLUME_INVENTORY_FIELDS='+','.join(sorted(k for k in row if re.fullmatch(r'[A-Za-z0-9_. /()-]{1,100}',k))),flush=True)
    containers=json.loads(subprocess.check_output(
        ['modal','container','list','--env','main','--json'],text=True,timeout=30))
    if containers!=[] or list(modal.Sandbox.list()):
        raise ValueError('active runtime inventory changed')
    print('OBSERVATION_UTC='+datetime.now(timezone.utc).isoformat(),flush=True)
    print('ACTIVE_CONTAINERS=0; ACTIVE_SANDBOXES=0',flush=True)
    print('NO_ALLOCATION; EGRESS_BYTE_LIMIT_AND_FULL_PERSISTENCE_REQUIRE_INDEPENDENT_EVIDENCE')


if __name__=='__main__':
    inspect_only()
