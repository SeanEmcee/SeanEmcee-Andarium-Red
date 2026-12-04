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
    for method,keys in (
        ('snapshot_directory',('path','timeout','ttl')),
        ('mount_image',('path','image')),
        ('create',('timeout','cpu','memory','runtime','block_network','outbound_domain_allowlist')),
        ('exec',('timeout','text'))):
        params=inspect.signature(getattr(modal.Sandbox,method)).parameters
        for key in keys:
            print('SDK_'+method.upper()+'_'+key.upper()+'='+str(key in params).upper())
    print('NO_ALLOCATION; EGRESS_BYTE_LIMIT_AND_FULL_PERSISTENCE_REQUIRE_INDEPENDENT_EVIDENCE')


if __name__=='__main__':
    inspect_only()
