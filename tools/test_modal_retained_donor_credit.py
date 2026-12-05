"""Resource-separated inspection and hash-pinned SDK source tests, offline."""
import ast
import hashlib
from pathlib import Path
from decimal import Decimal as D
from types import SimpleNamespace as N
from time import monotonic
import subprocess
import sys
import tempfile
import zipfile
import modal_retained_donor_inspection as i
from modal_retained_donor_promotion import MARKERS
from test_modal_compact_credit_budget import summary,RATES
from test_modal_retained_git_donor import reject,oid

def local():
    # Model the observed gross total using explicit illustrative component
    # values, NOT a fresh provider billing observation.
    baseline=summary(D('.20'))
    assert baseline.metered_cost==D('3.01932453')
    assert baseline.metered_cost+D(27)>D(30)
    v=i.admission(baseline,RATES)
    assert D(v['prior_reserve_usd'])==25 and D(v['attempt_reserve_usd'])==2
    assert D(v['transfer_upper_usd'])==D('.00125')
    assert D(v['compute_exposure_usd'])==D('28.39125')
    assert D(v['gross_exposure_usd'])==D('5.02057453')
    for change in (
        {'billed_cost':D('.01')},
        {'adjustments':baseline.adjustments|{'Free Storage':D(0)}},
        {'metered_cost_breakdown':baseline.metered_cost_breakdown|{'Network Egress':D('.01')}},
        {'metered_cost_breakdown':baseline.metered_cost_breakdown|{'Unknown':D(0)}},
        {'adjustments':baseline.adjustments|{'Credits':D(0)}},
    ):
        if change=={'adjustments':baseline.adjustments|{'Credits':D(0)}}:
            # Credits never reduce the independent compute upper bound.
            assert D(i.admission(N(**(vars(baseline)|change)),RATES)['compute_exposure_usd'])>=D('28.39')
        else:reject(lambda change=change:i.admission(N(**(vars(baseline)|change)),RATES))
    reject(lambda:i.admission(summary(D('.19')),RATES),fragment='below consumed-sixth')
    reject(lambda:i.admission(summary(D('1.90')),RATES),fragment='resource reservation')
    reject(lambda:i.admission(baseline,RATES|{'egress_gib_cost':D('100')}),fragment='resource reservation')
    reject(lambda:i.admission(baseline,RATES|{'egress_gib_cost':float('.04')}))
    # A real process deadline protects the offline test harness even when
    # an iterator or subprocess would otherwise block indefinitely.
    try:subprocess.run([sys.executable,'-c','import time;time.sleep(10)'],timeout=.2,check=True)
    except subprocess.TimeoutExpired:pass
    else:raise AssertionError('blocking process escaped deadline')
    with tempfile.TemporaryDirectory() as td:
        root=Path(td).resolve()
        reject(lambda:i.pinned_path(root,'a'*40,'b'*40,deadline=monotonic()-1),TimeoutError)
    reject(i.live_transport_gate,fragment='hard transfer and deadline')
    print('INSPECTION_BILLING_FIXTURE compute='+v['compute_exposure_usd']+' gross='+v['gross_exposure_usd']+'; NOT_LIVE_BILLING',flush=True)
    print(MARKERS[3],flush=True)

def sdk(path):
    # Inspect the real reviewed artifact without importing it, creating
    # a client, installing dependencies, or accessing any provider RPC.
    raw=Path(path).read_bytes()
    assert hashlib.sha256(raw).hexdigest()=='1bb631edeb7c4eae86be330430924784bf54b646cd16dc996a229c1ef81f6c9d'
    with zipfile.ZipFile(path) as z:
        source=z.read('modal/volume.py').decode()
    module=ast.parse(source)
    cls=next(n for n in module.body if isinstance(n,ast.ClassDef) and n.name=='_Volume')
    methods={n.name:n for n in cls.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))}
    for name in ('iterdir','read_file'):
        node=methods[name]
        args={a.arg for a in node.args.posonlyargs+node.args.args+node.args.kwonlyargs}
        assert 'path' in args
        if name=='iterdir':assert 'recursive' in args
        assert not args&{'max_bytes','byte_limit','limit_bytes','timeout','deadline','max_retries'}
        assert node.args.kwarg is None
        # Record exact surface and source facts for review; absence of a
        # parameter is not evidence of any server-side transfer guarantee.
        print('PINNED_SDK_METHOD '+name+' arguments='+','.join(sorted(args)),flush=True)
        calls=sorted({n.func.attr for n in ast.walk(node) if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute)})
        print('PINNED_SDK_METHOD_CALLS '+name+' '+','.join(calls),flush=True)
    print(MARKERS[4],flush=True)

if __name__=='__main__':
    if sys.argv[1:]==['--local']:local()
    elif len(sys.argv)==3 and sys.argv[1]=='--sdk':sdk(sys.argv[2])
    else:raise SystemExit('explicit local or SDK artifact qualification required')
