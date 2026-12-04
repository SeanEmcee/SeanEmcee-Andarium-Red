"""Credential-free targeted regression of final preparation receipt ordering."""
import ast
import contextlib
from decimal import Decimal
import io
import json
from pathlib import Path
import subprocess
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch

import modal_prepare_once as m

BASE='12d73fb2812f5eab7c8bd486bd6eafd1b9460910'
SOURCE='tools/modal_prepare_once.py'
MARKER='ACTUAL_PERSISTENT_LAYER_REMOTE_READBACK_PASS'
initial=Decimal('1.52507752')
ident={'phase':'source-prepared'}
seal='a'*64
total=8*1024**3

def workspace(meter,billed):
    return SimpleNamespace(billing=SimpleNamespace(summary=lambda **kwargs:
        SimpleNamespace(metered_cost=meter,billed_cost=billed)))

def old_sequence():
    # Execute the exact previously committed completion statements, rather
    # than recreating a hypothetical failure.
    tree=ast.parse(subprocess.check_output(['git','show',BASE+':'+SOURCE],text=True))
    run=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='run')
    put=next(n for n in ast.walk(run) if isinstance(n,ast.With) and any(
        isinstance(s,ast.Expr) and isinstance(s.value,ast.Call)
        and isinstance(s.value.func,ast.Name) and s.value.func.id=='put_once'
        and "result.json" in ast.unparse(s) for s in n.body))
    index=next(i for i,s in enumerate(put.body) if "result.json" in ast.unparse(s))
    final=next(n for n in ast.walk(run) if isinstance(n,ast.Try) and any(
        isinstance(s,ast.Expr) and ast.unparse(s)=='bill(w, initial)' for s in n.body))
    billing=next(s for s in final.body if isinstance(s,ast.Expr) and ast.unparse(s)=='bill(w, initial)')
    return compile(ast.Module(body=put.body[index:]+[billing],type_ignores=[]),SOURCE,'exec')

def capture(fn,meter,billed,*,deadline=None,write_error=False):
    calls=[]
    out=io.StringIO()
    w=workspace(meter,billed)
    real_bill=m.bill
    def bill(w,initial):
        calls.append('bill')
        return real_bill(w,initial)
    def put(vol,key,raw,cap):
        calls.append('receipt')
        assert key==m.CONTROL+'result.json'
        assert json.loads(raw)=={'generation':m.GEN,'identity':ident,
            'manifest_sha256':seal,'verified_bytes':total,'source_restore_verified':False}
        if write_error: raise OSError('simulated readback failure')
    error=None
    with patch.object(m,'bill',bill),patch.object(m,'put_once',put),contextlib.redirect_stdout(out):
        try: fn(w,monotonic()+30 if deadline is None else deadline)
        except (ValueError,TimeoutError,OSError) as e: error=e
    return calls,out.getvalue(),error

def main():
    prior=old_sequence()
    def old(w,end):
        exec(prior,dict(vars(m),vol=None,w=w,initial=initial,ident=ident,seal=seal,total=total,end=end))
    def new(w,end):
        m.complete_publication(None,w,initial,ident,seal,total,end)
    for meter,billed in ((initial,Decimal('0.01')),(initial+Decimal('3.01'),Decimal(0)),
                          (initial-Decimal('0.01'),Decimal(0)),(Decimal('NaN'),Decimal(0))):
        calls,output,error=capture(old,meter,billed)
        assert isinstance(error,ValueError) and calls==['receipt','bill'] and MARKER in output
        calls,output,error=capture(new,meter,billed)
        assert isinstance(error,ValueError) and calls==['bill'] and not output
    print('PRIOR_FALSE_COMPLETION_REPRODUCED_AND_REJECTED_CASES=4',flush=True)
    calls,output,error=capture(new,initial+Decimal('0.1'),Decimal(0))
    assert error is None and calls==['bill','receipt'] and MARKER in output
    calls,output,error=capture(new,initial,Decimal(0),deadline=monotonic()-1)
    assert isinstance(error,TimeoutError) and not calls and not output
    calls,output,error=capture(new,initial,Decimal(0),write_error=True)
    assert isinstance(error,OSError) and calls==['bill','receipt'] and not output
    print('FINAL_BILLING_BEFORE_COMPLETION_REGRESSION_PASS cases=7; NO_PROVIDER_ACCESS',flush=True)

if __name__=='__main__': main()
