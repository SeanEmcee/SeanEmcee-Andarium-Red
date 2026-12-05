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
from modal_compact_credit_budget import observation,number,validate_observation,rate_snapshot,PRIOR,ATTEMPT,MONTHLY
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

def admission(summary,rates):
    # Reuse exact resource-separated accounting. Storage is excluded from
    # compute exposure only with its independently authenticated offset.
    # Credits never lower the compute meter; preserve USD25 + USD2.
    v=validate_observation(observation(summary))
    rates=rate_snapshot(rates)
    gross=number(v['gross'])
    compute=number(v['compute_upper'])
    uncertainty=number(v['uncertainty'])
    transfer=Decimal(RESERVATION)/Decimal(GIB)*rates['egress_gib_cost']
    if gross<Decimal('3.01932453'):
        raise ValueError('inspection gross below consumed-sixth evidence')
    exposure=compute+uncertainty+PRIOR+ATTEMPT+transfer
    gross_exposure=gross+ATTEMPT+transfer
    if exposure>MONTHLY or gross_exposure>MONTHLY:
        raise ValueError('inspection conservative resource reservation unavailable')
    return {'observation':v,'rates':{k:str(val) for k,val in rates.items()},
            'prior_reserve_usd':str(PRIOR),'attempt_reserve_usd':str(ATTEMPT),
            'transfer_upper_usd':str(transfer),
            'compute_exposure_usd':str(exposure),
            'gross_exposure_usd':str(gross_exposure)}

def bill(workspace):
    return admission(workspace.billing.summary(cycle='2026-12'),workspace.billing.rates())

def live_transport_gate():
    # A local byte counter cannot prevent receipt of oversized RPC/HTTP
    # responses or account for SDK retries and protocol overhead. Never
    # authorize live calls based on an application payload budget alone.
    raise ValueError('live SDK hard transfer and deadline admission unverified')

def pinned_path(local,revision,oid,*,deadline=None):
    real_directory(local)
    if not re.fullmatch(r'[0-9a-f]{40}',revision) or not re.fullmatch(r'[0-9a-f]{40}',oid):raise ValueError('invalid independently pinned identity')
    seconds=20 if deadline is None else min(20,int(deadline-monotonic()))
    if seconds<=0:raise TimeoutError('inspection tree deadline reached')
    g=Guard(seconds,1)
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
        self.vol=vol;self.deadline=deadline;self.bytes=0;self.calls=0;self.rows=0
    def tick(self):
        if monotonic()>=self.deadline:raise TimeoutError('inspection deadline reached')
    def entry(self,path,kind):
        self.tick();self.calls+=1
        if self.calls>MAX_METADATA:raise ValueError('inspection metadata bound')
        # Volume.iterdir(directory) lists children, not the directory
        # itself. Resolve each exact entry from a bounded parent listing.
        parent=path.rpartition('/')[0] or '/'
        entries=iter(self.vol.iterdir(parent,recursive=False))
        try:
            matched=None
            for entry in entries:
                self.tick();self.rows+=1
                if self.rows>MAX_METADATA:raise ValueError('inspection metadata row bound')
                if entry.path.lstrip('/')!=path:continue
                if matched is not None or entry.type.name!=kind or type(entry.size) is not int or entry.size<0:
                    raise ValueError('exact retained path/type unavailable')
                matched=entry.size
            if matched is None:raise ValueError('exact retained path/type unavailable')
            self.tick()
            return matched
        finally:
            close=getattr(entries,'close',None)
            if close:close()
    def read(self,path,cap,*,expected_size=None):
        # Verify every ancestor as a directory and leaf as regular file,
        # before any content request. Provider metadata is not a mount proof.
        parts=path.split('/')
        if any(p in ('','.','..') for p in parts):raise ValueError('invalid retained read path')
        for i in range(1,len(parts)):self.entry('/'.join(parts[:i]),'DIRECTORY')
        size=self.entry(path,'FILE')
        if expected_size is not None and (type(expected_size) is not int or size!=expected_size):
            raise ValueError('retained metadata differs from independently pinned blob size')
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
    path=pinned_path(local,revision,oid,deadline=reader.deadline)
    reader.tick()
    raw=reader.read('aosp17/'+PROJECT+'/'+path,PAYLOAD_CAP)
    actual=hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()
    if actual!=oid:raise ValueError('retained checkout blob identity mismatch')
    return {'project':PROJECT,'revision':revision,'oid':oid,'path':path,'bytes':len(raw),'payload_charged':reader.bytes,'sha256':hashlib.sha256(raw).hexdigest(),'scope':'single-checkout-file-only'}

def exact_probe(reader,manifest_raw,reference_raw):
    """One independently proven regular file; no provider manifest or Git scan.

    The existing metadata checks remain mandatory. Never authorize live
    SDK transport from local fixture success or a known small file size.
    """
    from modal_retained_donor_target import manifest_pin,reference,PROJECT,TARGET_PATH
    manifest_pin(manifest_raw)
    proof=reference(reference_raw)
    if reader.bytes or reader.calls or reader.rows:
        raise ValueError('single-file inspection requires unused reader')
    size=proof['bytes']
    path='aosp17/'+PROJECT+'/'+TARGET_PATH
    reader.tick()
    raw=reader.read(path,size,expected_size=size)
    if raw!=reference_raw or hashlib.sha256(raw).hexdigest()!=proof['sha256']:
        raise ValueError('retained checkout exact reference differs')
    reader.tick()
    return proof|{'payload_charged':reader.bytes,'metadata_calls':reader.calls,
                  'metadata_rows':reader.rows,'scope':'single-checkout-file-only'}

def offline_donor_proof(donor_root,*,deadline):
    """Inspect an existing, locally available read-only donor, never fetch it.

    No SDK, RPC, retry, provider mount, allocation, credentials or writes.
    The caller must execute in an independently network-isolated environment
    with a hard external process deadline. The filesystem result is NOT a
    provider Volume receipt or evidence of current remote file availability.
    """
    from modal_changed_layer import readonly_mount
    from modal_offline_repo import pinned_donor_file
    from modal_retained_donor_target import TARGET_PATH,REFERENCE_BYTES,reference
    if not isinstance(donor_root,Path) or not donor_root.is_absolute():
        raise ValueError('existing absolute local donor root required')
    seconds=min(20,int(deadline-monotonic()))
    if seconds<=0:raise TimeoutError('offline donor deadline reached')
    guard=Guard(seconds,1)
    before=readonly_mount(donor_root)
    # Disallow network/FUSE and unknown filesystem types. This is still
    # local evidence, not a guarantee of underlying storage provenance.
    if before[2] not in (b'ext4',b'xfs',b'btrfs',b'tmpfs'):
        raise ValueError('unsupported local donor filesystem')
    raw=pinned_donor_file(guard,donor_root/PROJECT,tuple(TARGET_PATH.split('/')),OID,
                          donor_root=donor_root,expected_size=REFERENCE_BYTES)
    proof=reference(raw)
    if readonly_mount(donor_root)!=before:raise ValueError('local donor mount drift')
    guard.remaining()
    if monotonic()>=deadline:raise TimeoutError('offline donor deadline reached')
    return proof|{'scope':'existing-local-donor-only','provider_volume_verified':False}

def inspect(modal,local,dashboard,*,manifest_raw=None,reference_raw=None,authorized=False,exclusive=False):
    # No executable entrypoint; a separately reviewed authorization and
    # actual transfer/billing capacity are required before using this API.
    if authorized is not True or exclusive is not True:raise ValueError('separate inspection authority and exclusive workspace required')
    gate(dashboard,datetime.now(timezone.utc))
    live_transport_gate()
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
        # No remote manifest, full-tree fetch or arbitrary target selection.
        return exact_probe(reader,manifest_raw,reference_raw)
    finally:
        verify_idle()
        if list(modal.Sandbox.list()) or bill(workspace)!=initial:raise ValueError('inspection final idle/billing reconciliation differs')
