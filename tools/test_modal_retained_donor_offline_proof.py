"""Existing local donor proof, real read-only mounts, and exact SDK source audit."""
import ast
import base64
import hashlib
import json
from pathlib import Path
import sys
from time import monotonic
import zipfile
from modal_retained_donor_promotion import MARKERS
import modal_retained_donor_inspection as i
import modal_retained_donor_target as t
from test_modal_retained_git_donor import reject

def create(root,encoded):
    raw=base64.b64decode(Path(encoded).read_bytes().rstrip(b'\n'),validate=True)
    assert t.reference(raw)==t.EXACT_REFERENCE_PROOF
    for name in ('good','bad','wrongsize','link','writable','nested'):
        path=root/name/t.PROJECT/t.TARGET_PATH
        path.parent.mkdir(parents=True)
        if name=='link':
            path.symlink_to('/etc/passwd')
        elif name=='wrongsize':
            path.write_bytes(raw+b'x')
        elif name=='bad':
            path.write_bytes(bytes([raw[0]^1])+raw[1:])
        else:path.write_bytes(raw)
    other=root/'other'
    other.mkdir()
    (other/Path(t.TARGET_PATH).name).write_bytes(raw)

def check(root):
    def read(name):
        return i.offline_donor_proof(root/name,deadline=monotonic()+10)
    proof=read('good')
    assert proof==t.EXACT_REFERENCE_PROOF|{'scope':'existing-local-donor-only','provider_volume_verified':False}
    for name in ('bad','wrongsize','writable','nested'):
        reject(lambda name=name:read(name))
    reject(lambda:read('link'),OSError)
    reject(lambda:i.offline_donor_proof(root/'good',deadline=monotonic()-1),TimeoutError)
    reject(lambda:i.offline_donor_proof(Path('relative'),deadline=monotonic()+10))
    reject(i.live_transport_gate,fragment='hard transfer and deadline')
    print('LOCAL_DONOR_PROOF='+json.dumps(proof,sort_keys=True),flush=True)
    print(MARKERS[2],flush=True)

def sdk(path):
    assert hashlib.sha256(Path(path).read_bytes()).hexdigest()=='1bb631edeb7c4eae86be330430924784bf54b646cd16dc996a229c1ef81f6c9d'
    with zipfile.ZipFile(path) as z:
        sources={n:z.read(n).decode() for n in z.namelist() if n.startswith('modal/') and n.endswith('.py')}
    mod=ast.parse(sources['modal/volume.py'])
    cls=next(n for n in mod.body if isinstance(n,ast.ClassDef) and n.name=='_Volume')
    methods={n.name:n for n in cls.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))}
    read=methods['read_file']
    retry=[n for n in ast.walk(read) if isinstance(n,ast.Call) and ast.unparse(n.func)=='retry']
    assert len(retry)==1
    params={k.arg:ast.literal_eval(k.value) for k in retry[0].keywords}
    assert params['n_attempts']==5 and params['attempt_timeout'] is None
    for name in ('read_file','iterdir'):
        n=methods[name]
        assert n.args.kwarg is None
        assert not {a.arg for a in n.args.args+n.args.kwonlyargs}&{'n_attempts','max_retries','retry','timeout','deadline','max_bytes'}
    # Report actual config-related names for further review, without
    # mistaking an unrelated retry config for a supported Volume override.
    configs=[]
    for filename,source in sources.items():
        if filename.endswith('/config.py') or filename.endswith('/_config.py'):
            for line in source.splitlines():
                if 'retry' in line.lower() or 'timeout' in line.lower():
                    configs.append(filename+': '+line.strip()[:180])
    print('SDK_CONFIG_RETRY_TIMEOUT_CANDIDATES='+json.dumps(configs),flush=True)
    print('SDK_VOLUME_RETRY_LITERAL='+json.dumps(params,sort_keys=True),flush=True)
    # No supported override proved; no monkey patch or private RPC.
    reject(i.live_transport_gate,fragment='hard transfer and deadline')
    print(MARKERS[3],flush=True)

if __name__=='__main__':
    mode,*args=sys.argv[1:]
    if mode=='--create':create(Path(args[0]).resolve(),args[1])
    elif mode=='--check':check(Path(args[0]).resolve())
    elif mode=='--sdk':sdk(args[0])
    else:raise SystemExit('explicit isolated test mode required')
