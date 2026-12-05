"""Exact public blob and minimum-scope inspection; no provider requests."""
import ast
import base64
import hashlib
import json
from pathlib import Path
import sys
from time import monotonic
import zipfile
from datetime import datetime,timezone
import modal_retained_donor_inspection as i
import modal_retained_donor_target as t
from modal_retained_donor_promotion import MARKERS
from test_modal_retained_donor_promotion import Volume
from test_modal_retained_git_donor import reject

def actual(manifest_file,blob_file):
    manifest=Path(manifest_file).read_bytes()
    encoded=Path(blob_file).read_bytes()
    assert 0<len(encoded)<=8192
    raw=base64.b64decode(encoded.rstrip(b'\n'),validate=True)
    proof=t.reference(raw)
    assert t.manifest_pin(manifest)==t.REVISION
    path='aosp17/'+t.PROJECT+'/'+t.TARGET_PATH
    vol=Volume(path,raw)
    reader=i.Reader(vol,monotonic()+10)
    result=i.exact_probe(reader,manifest,raw)
    assert result['bytes']==len(raw) and result['payload_charged']==len(raw)
    assert vol.reads==[path] and result['metadata_calls']==len(path.split('/'))+1
    reject(lambda:i.exact_probe(reader,manifest,raw),fragment='unused reader')
    for size in (len(raw)-1,len(raw)+1):
        v=Volume(path,raw);v.size=size
        reject(lambda:i.exact_probe(i.Reader(v,monotonic()+10),manifest,raw),fragment='metadata differs')
        assert not v.reads
    v=Volume(path,raw);v.kind='SYMLINK'
    reject(lambda:i.exact_probe(i.Reader(v,monotonic()+10),manifest,raw));assert not v.reads
    bad=bytes([raw[0]^1])+raw[1:]
    v=Volume(path,bad)
    reject(lambda:i.exact_probe(i.Reader(v,monotonic()+10),manifest,raw),fragment='exact reference differs')
    assert v.reads==[path]
    v=Volume(path,raw)
    reject(lambda:i.exact_probe(i.Reader(v,monotonic()+10),manifest,bad),fragment='reference blob identity')
    assert not v.reads
    reject(lambda:i.exact_probe(i.Reader(v,monotonic()+10),manifest+b'\n',raw))
    assert not v.reads
    reject(lambda:i.exact_probe(i.Reader(v,monotonic()-1),manifest,raw),TimeoutError)
    assert not v.reads
    print('EXACT_PUBLIC_BLOB_RECEIPT='+json.dumps(proof,sort_keys=True),flush=True)
    print('SINGLE_FILE_FIXTURE payload=%d metadata_calls=%d metadata_rows=%d'%(len(raw),result['metadata_calls'],result['metadata_rows']),flush=True)
    print(MARKERS[2],flush=True)

def sdk(path):
    raw=Path(path).read_bytes()
    assert hashlib.sha256(raw).hexdigest()=='1bb631edeb7c4eae86be330430924784bf54b646cd16dc996a229c1ef81f6c9d'
    with zipfile.ZipFile(path) as z:
        source=z.read('modal/volume.py').decode()
    mod=ast.parse(source)
    cls=next(n for n in mod.body if isinstance(n,ast.ClassDef) and n.name=='_Volume')
    methods={n.name:n for n in cls.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))}
    # Inspect actual request expressions including timeout, retry and
    # response-consumption sites, not only the public method signature.
    for name in ('iterdir','read_file'):
        node=methods[name]
        for n in ast.walk(node):
            if not isinstance(n,ast.Call):continue
            f=ast.unparse(n.func)
            if any(k in f.lower() for k in ('volumelistfiles','volumegetfile','unary_stream','retry','get_session','read','get','gather','timeout','download','iter_chunk')):
                print('SDK_REQUEST_EXPRESSION '+name+' '+ast.unparse(n)[:700],flush=True)
        assert not {a.arg for a in node.args.args+node.args.kwonlyargs}&{'max_bytes','deadline','max_retries'}
    # Exact public bytes do not constrain a provider response; never
    # activate a live read with merely a small known upstream object.
    reject(i.live_transport_gate,fragment='hard transfer and deadline')
    print(MARKERS[3],flush=True)

if __name__=='__main__':
    if len(sys.argv)==4 and sys.argv[1]=='--actual':actual(sys.argv[2],sys.argv[3])
    elif len(sys.argv)==3 and sys.argv[1]=='--sdk':sdk(sys.argv[2])
    else:raise SystemExit('explicit isolated qualification required')
