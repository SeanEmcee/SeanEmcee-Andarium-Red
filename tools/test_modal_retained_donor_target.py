"""Independent manifest proof and raw Git object verification; no Modal access."""
import ast
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from time import monotonic
import zipfile
from modal_retained_donor_promotion import MARKERS
import modal_retained_donor_target as t
import modal_retained_donor_inspection as i
from test_modal_retained_git_donor import reject,oid

def git(path,*args):
    return subprocess.check_output(['git','-C',str(path),*args],timeout=10).strip().decode()

def local(manifest):
    raw=Path(manifest).read_bytes()
    assert t.manifest_pin(raw)==t.REVISION
    reject(lambda:t.manifest_pin(raw+b'\n'))
    with tempfile.TemporaryDirectory() as td:
        root=Path(td).resolve()
        git(root,'init','--object-format=sha1','-q')
        (root/'bin').mkdir()
        data=b'fixture target\n';(root/'bin'/'tool').write_bytes(data)
        (root/'other').write_bytes(b'other object')
        git(root,'add','.')
        git(root,'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','fixture')
        first=git(root,'rev-parse','HEAD')
        proof=t.prove_tree(root,first,oid(data),deadline=monotonic()+10,expected_blobs=2)
        assert proof['path']=='bin/tool' and proof['unique_blobs']==2
        # Alter HEAD and install a replacement ref: the exact old commit
        # and independently hashed raw tree must remain authoritative.
        (root/'bin'/'tool').write_bytes(b'changed')
        git(root,'add','.');git(root,'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','other')
        git(root,'replace',first,git(root,'rev-parse','HEAD'))
        assert t.prove_tree(root,first,oid(data),deadline=monotonic()+10,expected_blobs=2)==proof
        reject(lambda:t.prove_tree(root,first,oid(data),deadline=monotonic()+10,expected_blobs=3))
        reject(lambda:t.prove_tree(root,first,'a'*40,deadline=monotonic()+10))
        reject(lambda:t.prove_tree(root,first,oid(data),deadline=monotonic()-1),TimeoutError)
    print('INDEPENDENT_MANIFEST_PIN revision='+t.REVISION+' sha256='+hashlib.sha256(raw).hexdigest(),flush=True)
    print(MARKERS[5],flush=True)

def sdk(path):
    raw=Path(path).read_bytes()
    assert hashlib.sha256(raw).hexdigest()=='1bb631edeb7c4eae86be330430924784bf54b646cd16dc996a229c1ef81f6c9d'
    with zipfile.ZipFile(path) as z:
        mod=ast.parse(z.read('modal/volume.py').decode())
    cls=next(n for n in mod.body if isinstance(n,ast.ClassDef) and n.name=='_Volume')
    methods={n.name:n for n in cls.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))}
    for name in ('iterdir','read_file'):
        node=methods[name]
        calls=[]
        for n in ast.walk(node):
            if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr in ('VolumeListFiles2Request','VolumeListFilesRequest','VolumeGetFile2Request','VolumeGetFile2','unary_stream','get','get_session'):
                calls.append({'call':n.func.attr,'keywords':sorted(x.arg or '**' for x in n.keywords),'positional':len(n.args)})
        assert calls
        print('PINNED_SDK_TRANSPORT '+name+' '+json.dumps(calls,sort_keys=True),flush=True)
    reject(i.live_transport_gate,fragment='hard transfer and deadline')
    print(MARKERS[6],flush=True)

def actual(manifest,gitdir):
    proof=t.target(Path(manifest).read_bytes(),Path(gitdir).resolve(),deadline=monotonic()+20)
    print('INDEPENDENT_UPSTREAM_TARGET_PROOF='+json.dumps(proof,sort_keys=True),flush=True)
    print('RETAINED_MODAL_BYTES_UNINSPECTED',flush=True)

if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--local':local(sys.argv[2])
    elif len(sys.argv)==3 and sys.argv[1]=='--sdk':sdk(sys.argv[2])
    elif len(sys.argv)==4 and sys.argv[1]=='--actual':actual(sys.argv[2],sys.argv[3])
    else:raise SystemExit('explicit offline qualification required')
