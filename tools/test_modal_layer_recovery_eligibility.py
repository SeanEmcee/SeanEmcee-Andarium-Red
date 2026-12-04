"""Targeted block reservation and completion eligibility; no provider access."""
import ast
from copy import deepcopy
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch

import modal_changed_layer as layer
import modal_isolated_prepare as iso
import modal_prepare_once as controller
from modal_checkpoint_transport import PINS
from modal_dependency_ingress import encode
from modal_offline_kernel import KERNEL_SHA

BASE='8117882fb1cdb0863b29cc78273208cd4cd051c4'
SIZE=64*1024**2

def reject(fn,kind=ValueError):
    try: fn()
    except kind: return
    raise AssertionError('unsafe operation accepted')

def original(module,name):
    source=subprocess.check_output(['git','show',BASE+':tools/'+module.__name__+'.py'],text=True)
    node=next(n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name==name)
    ns=dict(vars(module))
    exec(compile(ast.Module(body=[node],type_ignores=[]),'previous','exec'),ns)
    return ns[name]

def capacity():
    with tempfile.TemporaryDirectory(prefix='andarium-capacity-') as t:
        root=Path(t).resolve()
        old=root/'old.ext4'
        original(layer,'allocate')(old,SIZE,monotonic()+30)
        assert old.stat().st_size==SIZE
        assert old.stat().st_blocks*512<SIZE, 'prior sparse allocation not reproduced on runner'
        reject(lambda:layer.allocated_image(old,SIZE))
        new=root/'new.ext4'
        layer.allocate(new,SIZE,monotonic()+30)
        layer.allocated_image(new,SIZE)
        subprocess.run(['e2fsck','-fn',str(new)],check=True,timeout=20,stdout=subprocess.DEVNULL)
        assert new.stat().st_blocks*512>=SIZE
        before=new.stat()
        reject(lambda:layer.allocate(new,SIZE,monotonic()+30),FileExistsError)
        assert new.stat().st_ino==before.st_ino and new.stat().st_blocks==before.st_blocks
        failed=root/'failed.ext4'
        with patch.object(layer.os,'posix_fallocate',side_effect=OSError('simulated ENOSPC')):
            reject(lambda:layer.allocate(failed,SIZE,monotonic()+30),OSError)
        assert not failed.exists()
        with patch.object(layer,'run',side_effect=subprocess.CalledProcessError(1,'mkfs.ext4')):
            reject(lambda:layer.allocate(failed,SIZE,monotonic()+30),subprocess.CalledProcessError)
        assert not failed.exists()
        reject(lambda:layer.allocate(failed,SIZE,monotonic()-1),TimeoutError)
        assert not failed.exists()
        assert old.exists() and new.exists()
        print('ACTUAL_FIXED_LAYER_BLOCK_RESERVATION_PASS old_blocks='+str(old.stat().st_blocks*512)+' new_blocks='+str(new.stat().st_blocks*512)+' logical='+str(SIZE),flush=True)

def receipts():
    gen='layer-fixture-future'
    ident=PINS|{'phase':'source-prepared','prepared_source_sha256':'a'*64,
                'kernel_sha256':KERNEL_SHA,'toolchain_sha256':'b'*64}
    seal='c'*64
    source='d'*40
    attempt={'source':source,'snapshot':PINS['snapshot'],'root':iso.ROOT_IMAGE,
             'timeout':1200,'max_credit_usd':'3','layer_bytes':SIZE,'generation':gen,
             'compute_ceiling_usd':'1.33603200'}
    result={'generation':gen,'identity':ident,'manifest_sha256':seal,
            'verified_bytes':SIZE,'source_restore_verified':False}
    def evidence(a=attempt,b=result):
        x,y=encode(a),encode(b)
        return {'source':source,'attempt':x,'result':y,
                'attempt_sha256':hashlib.sha256(x).hexdigest(),
                'result_sha256':hashlib.sha256(y).hexdigest()}
    good=evidence()
    def gate(e=good,g=gen,i=ident,s=seal,n=SIZE):
        return iso.verify_recovery_receipts(g,i,s,n,e)
    assert gate() is True
    reject(lambda:gate(None))
    reject(lambda:gate(good|{'result':good['result']+b' '}))
    reject(lambda:gate(good|{'attempt_sha256':'0'*64}))
    for a in (attempt|{'source':'e'*40},attempt|{'snapshot':'wrong'},
              attempt|{'root':'wrong'},attempt|{'generation':'layer-other'},
              attempt|{'layer_bytes':SIZE-1},attempt|{'timeout':1801},
              attempt|{'max_credit_usd':'4'},attempt|{'compute_ceiling_usd':'NaN'},
              attempt|{'compute_ceiling_usd':'1.51'}):
        reject(lambda a=a:gate(evidence(a)))
    for b in (result|{'manifest_sha256':'e'*64},result|{'verified_bytes':SIZE-1},
              result|{'source_restore_verified':True},result|{'source_restore_verified':0},
              result|{'identity':ident|{'toolchain_sha256':'e'*64}}):
        reject(lambda b=b:gate(evidence(b=b)))
    for consumed in ('layer-20261204-preparation-once','layer-20261204-preparation-corrected-once'):
        reject(lambda g=consumed:gate(evidence(attempt|{'generation':g},
                                             result|{'generation':g}),g=g))
    reject(lambda:gate(i=ident|{'phase':'build-resume'}))
    reject(lambda:gate(i=ident|{'kernel_sha256':'e'*64}))
    # Prior exact restore entry reached the image-writing function without
    # an authenticated completion receipt. No real restore/write is performed.
    class Reached(Exception): pass
    with tempfile.TemporaryDirectory() as t:
        root=Path(t).resolve()
        root_input,host,lower,backing,candidate,deps,donor=(root/n for n in
            ('root','host','lower','backing','candidate','deps','donor'))
        image=root/'image.ext4'
        limits=SimpleNamespace(payload=SIZE,expanded=SIZE,restore_seconds=120,validate=lambda:None)
        args=(None,gen,ident,seal,root_input,host,lower,image,backing,candidate,deps,donor,limits,60,1,0)
        with (patch.object(iso,'CANDIDATE',candidate),patch.object(iso.os,'geteuid',return_value=0),
              patch.object(iso,'verify_immutable_inputs'),patch.object(iso,'inspect_mount',return_value=iso.BASELINE),
              patch.object(iso,'mounted',return_value=True),
              patch.object(iso.os,'statvfs',return_value=SimpleNamespace(f_flag=os.ST_RDONLY,f_bavail=100*1024**3,f_frsize=1)),
              patch('modal_changed_layer.recover',side_effect=Reached) as recover):
            reject(lambda:original(iso,'restore_controller')(*args),Reached)
            recover.reset_mock()
            reject(lambda:iso.restore_controller(*args))
            recover.assert_not_called()
            reject(lambda:iso.restore_controller(*args,receipt_evidence=good),Reached)
            recover.assert_called_once()
        assert not image.exists()
    print('RECOVERY_RECEIPT_ELIGIBILITY_PASS valid_pinned invalid_seals identity_cost_phase consumed_generations prewrite_gate',flush=True)

def staged_import():
    source=Path(controller.__file__).read_text()
    fn=next(n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name=='stage_tools')
    names=next(ast.literal_eval(n.value) for n in fn.body if isinstance(n,ast.Assign) and
               any(isinstance(t,ast.Name) and t.id=='names' for t in n.targets))
    with tempfile.TemporaryDirectory() as t:
        for name in names:
            shutil.copyfile(Path(controller.__file__).parent/name,Path(t)/name)
        subprocess.run(['python3','-B','-c','import modal_prepare_guest; import modal_isolated_prepare'],
                       cwd=t,check=True,timeout=20)
    print('EXACT_GUEST_STAGED_IMPORT_CLOSURE_PASS',flush=True)

if __name__=='__main__':
    capacity()
    receipts()
    staged_import()
