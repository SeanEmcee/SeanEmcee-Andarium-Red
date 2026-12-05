"""Bounded read-only retained checkout inspection; deliberately no CLI or workflow launch.

Uses a caller-supplied authenticated Modal SDK (reviewed 1.6.4), a local
independently pinned Git tree, fresh owner capacity observation and separately
authorized inspection. No writes/creation/recovery. Payload reservation is
conservative application bytes, NOT a guarantee of SDK wire-byte accounting.
"""
from datetime import datetime,timezone,timedelta
from decimal import Decimal
import hashlib
import importlib.metadata
import json
from pathlib import Path
import re
from time import monotonic
from modal_existing_input_evidence import MANIFEST,CAP,pins
from modal_compact_completion import check_sixth_dashboard
from modal_compact_credit_budget import observation,number
from modal_offline_repo import Guard,real_directory
from modal_prepare_once import verify_idle

PROJECT='prebuilts/build-tools'
OID='0018ad1e20f62a4bb426908c9397ee1253954cd5'
VOLUME='andarium-red-cache'
VOLUME_ID='vo-qMUpcfTdKql3qArt9rksTX'
GIB=1024**3
PAYLOAD_CAP=8*1024**2
RESERVATION=32*1024**2
MAX_METADATA=64
MAX_SECONDS=60

def gate(dashboard,now):
    observed=check_sixth_dashboard(dashboard)
    if not observed<=now<=observed+timedelta(minutes=5):raise ValueError('inspection observation expired')
    if dashboard['storage_upper_bytes']>=150*GIB or dashboard['egress_upper_bytes']+RESERVATION>=GIB:
        raise ValueError('inspection capacity reservation unavailable')

def bill(workspace):
    v=observation(workspace.billing.summary(cycle='2026-12'))
    if number(v['gross'])<Decimal('3.01932453') or number(v['gross'])+Decimal('27')>Decimal('30'):
        # Preserve prior USD25 + USD2 reservation, even though all attempts
        # are consumed. With current gross this deliberately blocks until
        # separately reviewed resource-separated accounting is established.
        raise ValueError('inspection conservative gross reservation unavailable')
    return v

def pinned_path(local,revision,oid):
    real_directory(local)
    if not re.fullmatch(r'[0-9a-f]{40}',revision) or not re.fullmatch(r'[0-9a-f]{40}',oid):raise ValueError('invalid independently pinned identity')
    g=Guard(20,1)
    if g.git(local,'rev-parse','--show-object-format')!=b'sha1\n':raise ValueError('non-SHA1 tree')
    if g.git(local,'rev-parse',revision+'^{commit}').strip().decode()!=revision:raise ValueError('pin not exact commit')
    matches=[]
    from contextlib import closing
    with closing(g.tree_records(local,'git','ls-tree','-r','-z','--full-tree',revision)) as rows:
        for row in rows:
            meta,sep,name=row.partition(b'\t');parts=meta.split(b' ')
            if not sep or len(parts)!=3:raise ValueError('invalid pinned tree row')
            if parts[2].decode()==oid and parts[:2] in ([b'100644',b'blob'],[b'100755',b'blob']):
                path=name.decode('utf-8')
                if not re.fullmatch(r'[A-Za-z0-9_./+-]{1,512}',path) or any(p in ('','.','..') for p in path.split('/')):raise ValueError('unsupported pinned file path')
                matches.append(path)
                if len(matches)>32:raise ValueError('ambiguous pinned paths outside bound')
    if not matches:raise ValueError('target has no pinned regular checkout file')
    return sorted(matches)[0]

class Reader:
    def __init__(self,vol,deadline):
        self.vol=vol;self.deadline=deadline;self.bytes=0;self.calls=0
    def tick(self):
        if monotonic()>=self.deadline:raise TimeoutError('inspection deadline reached')
    def entry(self,path,kind):
        self.tick();self.calls+=1
        if self.calls>MAX_METADATA:raise ValueError('inspection metadata bound')
        entries=iter(self.vol.iterdir(path,recursive=False))
        try:
            entry=next(entries,None)
            if entry is None or entry.path.lstrip('/')!=path or entry.type.name!=kind or type(entry.size) is not int or entry.size<0 or next(entries,None) is not None:
                raise ValueError('exact retained path/type unavailable')
            self.tick()
            return entry.size
        finally:
            close=getattr(entries,'close',None)
            if close:close()
    def read(self,path,cap):
        # Verify every ancestor as a directory and leaf as regular file,
        # before any content request. Provider metadata is not a mount proof.
        parts=path.split('/')
        if any(p in ('','.','..') for p in parts):raise ValueError('invalid retained read path')
        for i in range(1,len(parts)):self.entry('/'.join(parts[:i]),'DIRECTORY')
        size=self.entry(path,'FILE')
        if size>cap or self.bytes+size>PAYLOAD_CAP:raise ValueError('inspection payload reservation exceeded')
        self.bytes+=size # charge before read, never refund on error
        out=bytearray();blocks=iter(self.vol.read_file(path))
        try:
            for block in blocks:
                self.tick()
                if not isinstance(block,bytes) or len(out)+len(block)>size:raise ValueError('retained read exceeded admitted metadata')
                out.extend(block)
        finally:
            close=getattr(blocks,'close',None)
            if close:close()
        if len(out)!=size:raise ValueError('retained read length differs')
        if self.entry(path,'FILE')!=size:raise ValueError('retained metadata changed')
        return bytes(out)

def probe(reader,local,revision,oid):
    path=pinned_path(local,revision,oid)
    raw=reader.read('aosp17/'+PROJECT+'/'+path,PAYLOAD_CAP)
    actual=hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()
    if actual!=oid:raise ValueError('retained checkout blob identity mismatch')
    return {'project':PROJECT,'revision':revision,'oid':oid,'path':path,'bytes':len(raw),'payload_charged':reader.bytes,'sha256':hashlib.sha256(raw).hexdigest(),'scope':'single-checkout-file-only'}

def inspect(modal,local,dashboard,*,authorized=False,exclusive=False):
    # No executable entrypoint; a separately reviewed authorization and
    # actual transfer/billing capacity are required before using this API.
    if authorized is not True or exclusive is not True:raise ValueError('separate inspection authority and exclusive workspace required')
    gate(dashboard,datetime.now(timezone.utc))
    if importlib.metadata.version('modal')!='1.6.4':raise ValueError('SDK drift')
    workspace=modal.Workspace.from_context();workspace.hydrate()
    if workspace.name!='seanemcee' or [e.name for e in modal.Environment.objects.list()]!=['main']:raise ValueError('workspace scope differs')
    if [v.name for v in modal.Volume.objects.list(environment_name='main')]!=[VOLUME]:raise ValueError('volume scope differs')
    verify_idle()
    if list(modal.Sandbox.list()):raise ValueError('workspace not idle')
    initial=bill(workspace)
    vol=modal.Volume.from_name(VOLUME,environment_name='main',create_if_missing=False);vol.hydrate()
    if vol.object_id!=VOLUME_ID:raise ValueError('retained Volume differs')
    reader=Reader(vol,monotonic()+MAX_SECONDS)
    try:
        revision=pins(reader.read(MANIFEST,CAP))[PROJECT]
        return probe(reader,local,revision,OID)
    finally:
        verify_idle()
        if list(modal.Sandbox.list()) or bill(workspace)!=initial:raise ValueError('inspection final idle/billing reconciliation differs')
