"""New deadline and original-donor regressions; no Modal access."""
import ast
import contextlib
import io
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

import modal_prepare_once as m
import modal_isolated_prepare as iso
from modal_checkpoint_transport import PINS
from modal_offline_kernel import KERNEL_SHA

BASE='7464078dc60d07b971c473ee35c48b3adaef30d1'

def original(name):
    source=subprocess.check_output(['git','show',BASE+':tools/modal_prepare_once.py'],text=True)
    fn=next(n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name==name)
    ns=dict(vars(m))
    exec(compile(ast.Module(body=[fn],type_ignores=[]),'previous','exec'),ns)
    return ns[name],ns

def reject(fn,kind):
    try: fn()
    except kind: return
    raise AssertionError('unsafe operation accepted')

def deadline_tests():
    for name,binary in (('text_exec',False),('binary_exec',True)):
        old,ns=original(name)
        clock=[0.]
        class Process:
            stdout=[b'abc' if binary else 'abc']
            def wait(self):
                clock[0]=11.
                return 0
        sb=SimpleNamespace(exec=lambda *a,**kw:Process())
        def call(fn):
            return b''.join(fn(sb,['fixture'],10,3)) if binary else fn(sb,['fixture'],10)
        ns['monotonic']=lambda:clock[0]
        # remaining() is an existing function with module globals.
        with patch.object(m,'monotonic',side_effect=lambda:clock[0]):
            assert call(old)==(b'abc' if binary else 'abc')
            clock[0]=0.
            reject(lambda:call(getattr(m,name)),TimeoutError)
            clock[0]=0.
            class Timely(Process):
                def wait(self): return 0
            sb.exec=lambda *a,**kw:Timely()
            assert call(getattr(m,name))==(b'abc' if binary else 'abc')
    with patch.object(m,'monotonic',return_value=100):
        assert m.preparation_window(1000,200)==(800,700)
        reject(lambda:m.preparation_window(1000,0),ValueError)
    with patch.object(m,'monotonic',return_value=201):
        reject(lambda:m.preparation_window(1000,200),ValueError)
    print('DEADLINE_REGRESSION_PASS late_text late_binary timely_commands billing_elapsed_reserve invalid_reserve',flush=True)

def donor_tests():
    # Real non-stacked read-only bind of a disposable directory.
    with tempfile.TemporaryDirectory(prefix='andarium-donor-',dir='/tmp') as t:
        base=Path(t).resolve()
        src=base/'source'; src.mkdir()
        (src/'receipt').write_bytes(b'original')
        ro=base/'readonly'; ro.mkdir()
        alias=base/'alias'; alias.symlink_to(ro)
        subprocess.run(['mount','--bind',str(src),str(ro)],check=True,timeout=10)
        try:
            subprocess.run(['mount','-o','remount,bind,ro',str(ro)],check=True,timeout=10)
            iso.verify_immutable_inputs(ro)
            reject(lambda:iso.verify_immutable_inputs(ro,src),ValueError)
            reject(lambda:iso.verify_immutable_inputs(alias),ValueError)
            reject(lambda:iso.verify_immutable_inputs(ro/'missing'),ValueError)
            # Test the actual restore entry before it can write anything.
            # No fabricated capacity, no provider, no restore fixture payload.
            candidate=base/'candidate'
            other=[base/n for n in ('host','layer','backing')]
            for p in [candidate,*other]: p.mkdir()
            root=ro/'root'; lower=ro/'lower'; deps=ro/'deps'
            # Create via original disposable path, visible through RO bind.
            for n in ('root','lower','deps'): (src/n).mkdir()
            ident=PINS|{'phase':'source-prepared','kernel_sha256':KERNEL_SHA,
                'prepared_source_sha256':'a'*64,'toolchain_sha256':'b'*64}
            limits=SimpleNamespace(payload=64*1024**2,expanded=64*1024**2,
                                   restore_seconds=120,validate=lambda:None)
            with patch.object(iso,'CANDIDATE',candidate),patch('modal_changed_layer.recover') as recover:
                reject(lambda:iso.restore_controller(None,'layer-fixture',ident,'c'*64,
                    root,other[0],lower,other[1]/'image.ext4',other[2],candidate,deps,
                    src,limits,60,1,0),ValueError)
                recover.assert_not_called()
            assert (ro/'receipt').read_bytes()==b'original'
        finally:
            subprocess.run(['umount',str(ro)],check=True,timeout=10)
        assert (src/'receipt').read_bytes()==b'original'
    print('ORIGINAL_DONOR_CONFINEMENT_PASS read_only writable redirected missing restore_rejected_before_write',flush=True)

if __name__=='__main__':
    deadline_tests()
    donor_tests()
