"""Source-only recovery probe and local regression; never allocate a VM.

A future authorized host must send exactly the declared manifest bytes,
observe bounded structured progress, enforce its own hard provider timeout,
and stop on any failure. No marker, Volume, compiler, or provider calls.
"""
import hashlib
import inspect
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic

from modal_existing_input_evidence import MANIFEST_SHA, SAMPLE, CAP, pins
from modal_restored_base_verify import git, verify_projects


def read_declared(stream, count):
    if type(count) is not int or not 0 < count <= 2097152:
        raise ValueError('invalid manifest length')
    raw = stream.read(count)
    if len(raw) != count:
        raise ValueError('manifest input truncated')
    return raw


def guest_source():
    """Self-contained source to be reviewed for a future bounded allocation."""
    return (
        'import hashlib,json,os,platform,re,subprocess,sys,xml.etree.ElementTree as ET\n'
        'from pathlib import Path,PurePosixPath\n'
        + 'MANIFEST_SHA=' + repr(MANIFEST_SHA) + '\n'
        + 'SAMPLE=' + repr(SAMPLE) + '\n'
        + inspect.getsource(pins) + '\n'
        + inspect.getsource(git) + '\n'
        + inspect.getsource(verify_projects) + '\n'
        + inspect.getsource(read_declared) + '\n'
        + r"""
def emit(phase, **fields):
    print(json.dumps({'phase':phase, **fields},sort_keys=True),flush=True)
emit('guest_started')
try:
    if platform.system() != 'Linux' or platform.machine() != 'x86_64':
        raise ValueError('wrong guest architecture')
    root = Path('/work/aosp17')
    if not (root/'.repo/manifest.xml').is_file():
        raise ValueError('snapshot repo manifest missing')
    emit('manifest_input_begin')
    raw = read_declared(sys.stdin.buffer, int(sys.argv[1]))
    expected = pins(raw)
    emit('manifest_verified',count=len(expected))
    count = verify_projects(root,expected,workers=4,timeout=180,
        progress=lambda done,total,elapsed:emit('base_progress',done=done,total=total,elapsed=elapsed))
    if count != 1239:
        raise ValueError('incomplete base verification')
    emit('base_identity_complete',count=count)
except Exception as exc:
    # No environment contents or arbitrary subprocess stderr in the receipt.
    emit('failed',error=type(exc).__name__)
    raise SystemExit(1) from None
"""
    )


def original_verify(root, expected):
    """Historical five-command verifier for the local before/after comparison."""
    for name, revision in expected.items():
        path = root / name
        if not path.is_dir() or path.resolve(strict=True) != path:
            raise ValueError('missing or redirected project')
        if Path(git(path,'rev-parse','--show-toplevel')).resolve(strict=True)!=path:
            raise ValueError('enclosing repository')
        gd=Path(git(path,'rev-parse','--absolute-git-dir')).resolve(strict=True)
        common=Path(git(path,'rev-parse','--path-format=absolute','--git-common-dir')).resolve(strict=True)
        if not gd.is_relative_to(root) or not common.is_relative_to(root):
            raise ValueError('external Git metadata')
        if git(path,'rev-parse','HEAD')!=revision or git(path,'cat-file','-t',revision)!='commit':
            raise ValueError('wrong revision or object')
    return len(expected)


def selftest():
    import shutil
    import tempfile
    from unittest.mock import patch
    import modal_restored_base_verify as owner
    compile(guest_source(),'<base-diagnostic-probe>','exec')
    # A pipe stays open after writing exactly the input bytes. The old read
    # waits for EOF; the new length-framed reader returns without it.
    for length,should_pass in ((3,True),(4,False)):
        child=subprocess.Popen([sys.executable,'-c',inspect.getsource(read_declared)+'\nimport sys\nsys.stdout.buffer.write(read_declared(sys.stdin.buffer,int(sys.argv[1])))',str(length)],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        try:
            child.stdin.write(b'abc');child.stdin.flush()
            if should_pass:
                assert child.wait(timeout=3)==0
                assert child.stdout.read()==b'abc'
            else:
                child.stdin.close()
                assert child.wait(timeout=3)!=0
        finally:
            if child.poll() is None:
                child.kill();child.wait()
            child.stdin.close();child.stdout.close()
    assert read_declared(io.BytesIO(b'abcTAIL'),3)==b'abc'
    with tempfile.TemporaryDirectory() as temp:
        root=Path(temp).resolve()
        seed=root/'seed';seed.mkdir()
        subprocess.run(['git','init','-q',str(seed)],check=True)
        subprocess.run(['git','-C',str(seed),'-c','user.name=Fixture','-c','user.email=fixture@localhost','commit','--allow-empty','-qm','fixture'],check=True)
        revision=git(seed,'rev-parse','HEAD')
        expected={}
        for n in range(1239):
            name='project-'+str(n)
            shutil.copytree(seed,root/name)
            expected[name]=revision
        t=monotonic()
        assert original_verify(root,expected)==1239
        old=monotonic()-t
        seen=[]
        t=monotonic()
        with patch.object(owner,'git',wraps=owner.git) as counted:
            assert verify_projects(root,expected,workers=4,timeout=180,progress=lambda *x:seen.append(x))==1239
            assert counted.call_count==2478
        new=monotonic()-t
        assert seen[0][0]==0 and seen[-1][0]==1239 and len(seen)==26
        print('LOCAL_GIT_1239_BASELINE_SECONDS='+str(round(old,3)),flush=True)
        print('LOCAL_GIT_1239_OPTIMIZED_SECONDS='+str(round(new,3)),flush=True)
        print('GIT_PROCESS_COUNT_6195_TO_2478',flush=True)
        for bad in ({'project-0':'0'*40},{'missing':revision}):
            try: verify_projects(root,bad,workers=1,timeout=10)
            except (ValueError,OSError,subprocess.CalledProcessError): pass
            else: raise AssertionError('invalid project accepted')
        try: verify_projects(root,expected,timeout=0.000001)
        except TimeoutError: pass
        else: raise AssertionError('phase deadline not enforced')
    print('PASS: actual 1239 Git checkout benchmark, exact process count, bounded progress, input framing, failure and deadline rejection; local only')


if __name__=='__main__':
    if sys.argv[1:]==['--selftest']:
        selftest()
    else:
        raise SystemExit('no provider execution or allocation entry point')
