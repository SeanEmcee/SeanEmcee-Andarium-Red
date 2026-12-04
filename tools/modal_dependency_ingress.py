"""Bounded no-VM delivery to a new immutable dependency generation.

No creation of accounts, apps, images, volumes or sandboxes. No retry,
force upload, deletion, GitHub cache write or automatic build activation.
The explicit owner dashboard evidence must be fresh, independently reviewed
and corroborated by live authenticated inventory and billing. A receipt
inside the donor is never a substitute for an independently logged seal.
"""
import argparse
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import subprocess
from time import monotonic

from modal_existing_input_evidence import MANIFEST, CAP, SNAPSHOT, pins, read_bounded
from modal_offline_repo import Guard, real_directory
from modal_offline_kernel import KERNEL_SHA, KERNEL_CAP, sha_file
from modal_vm_qualification import inspect_provider, VOLUME

GIB=1024**3
TIB=1024*GIB
PREFIX='andarium-offline-inputs/v1/'
AUX_CAP=GIB
HOST_CAP=256*1024**2
TOTAL_CAP=1536*1024**2
META_CAP=128*1024
HOST_SEAL='82c371f7b095b84a7e63deb9a7eb6e660f9d5bee36931ef2c92f8890c6a3046e'
HOST_BYTES=167168688
PINS={'red':'9c8ef6179fc2eac39b206f6afdd2beff350aa999',
      'kernarium':'fbe12ee72d195f0241c4fc24090a98b259026604','snapshot':SNAPSHOT}
HEX=re.compile(r'[0-9a-f]{64}')
DEB=re.compile(r'[A-Za-z0-9_.+%~-]+\.deb')


def encode(x):
    return json.dumps(x,sort_keys=True,separators=(',',':')).encode()+b'\n'


def file_hash(path,size,seal,guard):
    if type(size) is not int or size<=0 or not HEX.fullmatch(seal):
        raise ValueError('invalid independent file identity')
    if sha_file(path,size,guard)!=(size,seal):
        raise ValueError('input identity mismatch: '+path.name)


def plan(root,aux_bytes,aux_seal,seconds):
    guard=Guard(seconds,1)
    real_directory(root)
    if set(p.name for p in root.iterdir())!={'auxiliary.tar','kernel.tar.gz','host'}:
        raise ValueError('unexpected donor layout')
    if not 0<aux_bytes<=AUX_CAP:
        raise ValueError('auxiliary reservation exceeded')
    file_hash(root/'auxiliary.tar',aux_bytes,aux_seal,guard)
    kernel_size,kernel_sha=sha_file(root/'kernel.tar.gz',KERNEL_CAP,guard)
    if kernel_sha!=KERNEL_SHA:
        raise ValueError('kernel archive pin mismatch')
    host=real_directory(root/'host')
    size,seal=sha_file(host/'manifest.txt',META_CAP,guard)
    if seal!=HOST_SEAL:
        raise ValueError('host differs from actual qualified package bundle')
    raw=(host/'manifest.txt').read_bytes()
    if hashlib.sha256(raw).hexdigest()!=HOST_SEAL:
        raise ValueError('host receipt changed')
    lines=raw.decode('ascii').splitlines()
    if len(lines)<2 or len(lines)>513:
        raise ValueError('host receipt entries out of bounds')
    header=lines[0].split()
    if len(header)!=3 or header[0]!='andarium-host-v1' or not HEX.fullmatch(header[1]) or header[2]!=str(HOST_BYTES):
        raise ValueError('host receipt baseline or bytes differ')
    files={'auxiliary.tar':(aux_bytes,aux_seal),'kernel.tar.gz':(kernel_size,KERNEL_SHA),
           'host/manifest.txt':(size,HOST_SEAL)}
    total=0
    for line in lines[1:]:
        fields=line.split()
        if len(fields)!=3:
            raise ValueError('invalid host package receipt')
        digest,n,name=fields
        key='host/'+name
        if not DEB.fullmatch(name) or key in files or not n.isdigit() or not 0<int(n)<=HOST_CAP-total:
            raise ValueError('invalid host package entry')
        size=int(n)
        file_hash(host/name,size,digest,guard)
        files[key]=(size,digest)
        total+=size
    if total!=HOST_BYTES or set('host/'+p.name for p in host.iterdir())!={k for k in files if k.startswith('host/')}:
        raise ValueError('host package set differs')
    payload=sum(v[0] for v in files.values())
    if payload+2*META_CAP+4096*(len(files)+2)>TOTAL_CAP:
        raise ValueError('aggregate storage reservation exceeded')
    receipt=encode({'schema':1,'pins':PINS,'files':{k:{'bytes':v[0],'sha256':v[1]} for k,v in files.items()},
                    'payload_bytes':payload})
    if len(receipt)>META_CAP:
        raise ValueError('delivery manifest exceeds cap')
    return files,receipt


def owner_gate(evidence,deadline):
    if set(evidence)!={'workspace','observed_utc','storage_upper_bytes','egress_upper_bytes',
                       'storage_allowance_bytes','egress_allowance_bytes','included_compute_usd',
                       'monthly_limit_usd','out_of_pocket_limit_usd'}:
        raise ValueError('fresh reviewed dashboard evidence required')
    if evidence['workspace']!='seanemcee':
        raise ValueError('dashboard scope mismatch')
    observed=datetime.fromisoformat(evidence['observed_utc'])
    now=datetime.now(timezone.utc)
    if observed.tzinfo is None or not now-timedelta(minutes=15)<=observed<=now:
        raise ValueError('owner dashboard evidence expired')
    if now+timedelta(seconds=max(0,deadline-monotonic()))>observed+timedelta(minutes=30):
        raise ValueError('delivery deadline exceeds reviewed evidence window')
    for k in ('storage_upper_bytes','egress_upper_bytes','storage_allowance_bytes','egress_allowance_bytes'):
        if type(evidence[k]) is not int or evidence[k]<0:
            raise ValueError('invalid capacity evidence')
    if (evidence['storage_allowance_bytes']!=TIB or evidence['egress_allowance_bytes']!=TIB or
        evidence['storage_upper_bytes']+TOTAL_CAP+GIB>TIB or
        evidence['egress_upper_bytes']+TOTAL_CAP+GIB>TIB):
        raise ValueError('storage or readback headroom inadequate')
    if any(type(evidence[k]) is not int for k in ('included_compute_usd','monthly_limit_usd','out_of_pocket_limit_usd')) or (
        evidence['included_compute_usd'],evidence['monthly_limit_usd'],evidence['out_of_pocket_limit_usd'])!=(30,30,0):
        raise ValueError('spending limits differ')


def deliver(root,generation,aux_bytes,aux_seal,evidence,seconds):
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,63}',generation):
        raise ValueError('invalid immutable generation')
    if not 0<seconds<=900:
        raise ValueError('delivery timeout outside reviewed window')
    deadline=monotonic()+seconds
    def remain():
        t=deadline-monotonic()
        if t<=0:
            raise TimeoutError('delivery deadline reached')
        return t
    owner_gate(evidence,deadline)
    files,receipt=plan(root,aux_bytes,aux_seal,max(1,int(remain())))
    owner_gate(evidence,deadline)
    import modal
    from modal.exception import NotFoundError
    if importlib.metadata.version('modal')!='1.6.4':
        raise ValueError('SDK version drift')
    w=modal.Workspace.from_context()
    w.hydrate()
    if w.name!='seanemcee':
        raise ValueError('workspace identity mismatch')
    inspect_provider(modal)
    if json.loads(subprocess.check_output(['modal','container','list','--env','main','--json'],
           timeout=min(30,remain()),text=True))!=[]:
        raise ValueError('active containers')
    vol=modal.Volume.from_name(VOLUME,environment_name='main',create_if_missing=False)
    pins(read_bounded(vol,MANIFEST,CAP))
    historical=json.loads(read_bounded(vol,'andarium-snapshot/snapshot_verified.json',4096))
    if historical.get('image_id')!=SNAPSHOT or historical.get('manifest_projects_verified_before_snapshot')!=1239:
        raise ValueError('original snapshot receipt mismatch')
    def billing():
        remain()
        s=w.billing.summary(cycle='2026-12')
        if any(type(v) is not Decimal or not v.is_finite() for v in (s.metered_cost,s.billed_cost)):
            raise ValueError('invalid billing values')
        if s.billed_cost!=0 or s.metered_cost<0 or max(s.metered_cost,Decimal('1.61507752'))+7>30:
            raise ValueError('monthly or net spending gate failed')
        return s.metered_cost
    initial=billing()
    prefix=PREFIX+generation+'/'
    try:
        rows=vol.iterdir(prefix,recursive=False)
        if next(iter(rows),None) is not None:
            raise FileExistsError('immutable generation exists')
    except (NotFoundError,FileNotFoundError):
        pass
    # Fresh scope and readback bounds before first provider write. The caller
    # must enforce an external hard timeout covering SDK upload and readback.
    owner_gate(evidence,deadline)
    billing()
    import io
    attempt=encode({'schema':1,'pins':PINS,'generation':generation,'receipt_sha256':hashlib.sha256(receipt).hexdigest(),'reservation':TOTAL_CAP})
    def put(key,source):
        remain()
        with vol.batch_upload(force=False) as batch:
            batch.put_file(source,'/'+prefix+key)
        remain()
    def check_bytes(key,raw):
        remain()
        if read_bounded(vol,prefix+key,len(raw))!=raw:
            raise ValueError('metadata readback differs')
    put('attempt.json',io.BytesIO(attempt))
    check_bytes('attempt.json',attempt)
    # Validate every file before opening the non-overwriting batch.
    for key,(size,seal) in files.items():
        remain()
        file_hash(root/key,size,seal,Guard(max(1,int(remain())),1))
    owner_gate(evidence,deadline)
    billing()
    # One bounded batch instead of per-package upload transactions. The
    # attempt record remains exclusive; a partial generation is never used.
    with vol.batch_upload(force=False) as batch:
        for key in files:
            remain()
            batch.put_file(str(root/key),'/'+prefix+key)
    remain()
    for key,(size,seal) in files.items():
        remain()
        h=hashlib.sha256()
        count=0
        for block in vol.read_file(prefix+key):
            remain()
            if not isinstance(block,bytes) or len(block)>size-count:
                raise ValueError('remote payload exceeds exact reservation')
            count+=len(block)
            h.update(block)
        if count!=size or h.hexdigest()!=seal:
            raise ValueError('remote payload readback mismatch')
        print('RETAINED_INPUT_VERIFIED='+key+' bytes='+str(count),flush=True)
    if billing()<initial:
        raise ValueError('billing observation regressed')
    owner_gate(evidence,deadline)
    put('manifest.json',io.BytesIO(receipt))
    check_bytes('manifest.json',receipt)
    billing()
    print('RETAINED_DEPENDENCY_GENERATION='+prefix,flush=True)
    print('INDEPENDENT_RETAINED_DEPENDENCY_MANIFEST_SHA256='+hashlib.sha256(receipt).hexdigest(),flush=True)
    print('ALL_INPUT_BYTES_REMOTE_READBACK_PASS; NO_VM_OR_COMPILE_ADMISSION',flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,required=True)
    p.add_argument('--aux-bytes',type=int,required=True)
    p.add_argument('--aux-seal',required=True)
    p.add_argument('--seconds',type=int,required=True)
    p.add_argument('--generation')
    p.add_argument('--owner-evidence',type=Path)
    a=p.parse_args()
    if a.generation and a.owner_evidence:
        if a.owner_evidence.stat().st_size>4096:
            raise ValueError('owner evidence exceeds bound')
        deliver(a.root,a.generation,a.aux_bytes,a.aux_seal,json.loads(a.owner_evidence.read_text()),a.seconds)
    elif not a.generation and not a.owner_evidence:
        files,receipt=plan(a.root,a.aux_bytes,a.aux_seal,a.seconds)
        print('LOCAL_DELIVERY_PLAN_SHA256='+hashlib.sha256(receipt).hexdigest(),flush=True)
        print('LOCAL_DELIVERY_PLAN_BYTES='+str(sum(v[0] for v in files.values())),flush=True)
        print('NO_PROVIDER_WRITE',flush=True)
    else:
        p.error('immutable generation and independently reviewed fresh owner evidence both required')
