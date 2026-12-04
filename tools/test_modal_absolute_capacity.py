"""Absolute owner capacity regression. No provider imports or calls."""
import ast
import subprocess
from unittest.mock import patch, Mock
from pathlib import Path

import modal_prepare_once as m

BASE='b8e32ff9a710695b9346031d6572994945776776'
G=m.GIB
E={'storage_upper_bytes':146*G,'egress_upper_bytes':0,
   'storage_allowance_bytes':1024*G,'egress_allowance_bytes':1024*G}

def reject(fn,fragment):
    try:
        fn()
    except ValueError as exc:
        assert fragment in str(exc),str(exc)
    else:
        raise AssertionError('unsafe capacity admitted')

def main():
    # Execute the exact prior admission function; isolate the independent
    # freshness check so this test addresses capacity rather than time.
    old=ast.parse(subprocess.check_output(['git','show',BASE+':tools/modal_prepare_once.py'],text=True))
    fn=next(n for n in old.body if isinstance(n,ast.FunctionDef) and n.name=='admission')
    ns=dict(vars(m),owner_gate=Mock())
    exec(compile(ast.Module(body=[fn],type_ignores=[]),'old','exec'),ns)
    ns['admission'](E,1)
    assert m.EGRESS_CAP==33*G
    assert m.STORAGE_RESERVE>10*G
    with patch.object(m,'owner_gate',Mock()):
        reject(lambda:m.admission(E,1),'storage projected=')
        reject(lambda:m.admission(E|{'storage_upper_bytes':0},1),'egress projected=')
    # Strict boundary arithmetic with hypothetical smaller reservations only;
    # this does NOT qualify any alternate transport.
    assert m.absolute_capacity(E|{'storage_upper_bytes':149*G,'egress_upper_bytes':G-2},G-1,1) is None
    reject(lambda:m.absolute_capacity(E|{'storage_upper_bytes':149*G},G,1),'storage projected=')
    reject(lambda:m.absolute_capacity(E|{'egress_upper_bytes':G-1},1,1),'egress projected=')
    reject(lambda:m.absolute_capacity(E|{'storage_upper_bytes':True},1,1),'invalid absolute capacity evidence')
    reject(lambda:m.absolute_capacity(E|{'egress_upper_bytes':-1},1,1),'invalid absolute capacity evidence')
    reject(lambda:m.absolute_capacity(E,0,1),'invalid absolute capacity evidence')
    reject(lambda:m.absolute_capacity(E,1,True),'invalid absolute capacity evidence')
    # Actual run() must stop before any provider import, even with a
    # hypothetical valid approval supplied by a fixture.
    with patch.object(m,'load_authorization',return_value=E),patch.object(m,'owner_gate',Mock()),patch.object(m.shutil,'disk_usage') as disk,patch.object(m,'inspect_provider') as provider:
        reject(m.run,'absolute owner capacity ceiling')
        disk.assert_not_called()
        provider.assert_not_called()
    assert not (Path(m.__file__).resolve().parent.parent/'docs/modal-preparation-next-authorization.json').exists()
    print('ABSOLUTE_CAPACITY_PRIOR_DEFECT_REPRODUCED; STRICT_BOUNDARIES_PASS',flush=True)
    print('CURRENT_8GIB_LAYER_33GIB_TRANSFER_PLAN_BLOCKED_BEFORE_PROVIDER_ACCESS; NO_AUTHORIZATION',flush=True)

if __name__=='__main__': main()
