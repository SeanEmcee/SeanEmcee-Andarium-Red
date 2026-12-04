"""One authorized VM, read-only retained inputs, bounded external publication.

No provider launch on import. Evidence admission must pass before the
exclusive attempt marker. All provider creation is confined to this entry.
The guest receives no credentials and no writable Volume mount.
"""
from datetime import datetime, timezone, timedelta
from decimal import Decimal
import hashlib
import importlib.metadata
import io
import json
import os
from pathlib import Path
import subprocess
import shutil
import signal
import tempfile
import sys
from time import monotonic

from modal_dependency_ingress import owner_gate, encode
from modal_existing_input_evidence import SNAPSHOT, MANIFEST, CAP, pins, read_bounded
from modal_retained_prepare import verify_receipts, ROOT, SEAL
from modal_clean_host_root import PREFIX as ROOT_PREFIX
from modal_isolated_prepare import ROOT_SEAL
from modal_qualification_admission import ROOT_IMAGE, rates_per_second
from modal_vm_qualification import inspect_provider, VOLUME
from modal_checkpoint_transport import (PINS, CHUNK, MANIFEST_CAP, prefix, identity,
                                        ModalVolumeStore, publish, verified_chunks)
from modal_checkpoint_transaction import DeadlineStore
from modal_prepare_guest import SIZE, IMAGE

from modal_next_preparation_admission import (NEXT_KEY, GEN, CONTROL, load_authorization,
                                              verify_prior_attempts)
PROBE_BYTES=16*1024**2
GIB=1024**3
REMOTE_CAP=SIZE+MANIFEST_CAP+4096*((SIZE+CHUNK-1)//CHUNK+2)
# Probe plus output plus independent readback; use conservative margins.
EGRESS_CAP=4*SIZE+GIB
TIMEOUT=1800
CREDIT=Decimal('3')
TOOLS_CAP=4*1024**2
STORAGE_RESERVE=REMOTE_CAP+PROBE_BYTES+2*GIB


def remaining(end):
    n=int(end-monotonic())
    if n<=0:
        raise TimeoutError('single preparation deadline elapsed')
    return n


def absolute_capacity(evidence,storage_reserve,egress_reserve):
    """User ceilings are absolute, not merely starting dashboard values.

    Reserve the complete bounded transaction, including failed/orphan
    publication. Included provider allowances cannot enlarge owner limits.
    This is admission arithmetic, not a provider-enforced account quota.
    """
    blocked=[]
    for kind,reserve,cap in (('storage',storage_reserve,150*GIB),
                             ('egress',egress_reserve,GIB)):
        used=evidence.get(kind+'_upper_bytes')
        if (type(used) is not int or used<0 or
            type(reserve) is not int or reserve<=0):
            raise ValueError('invalid absolute capacity evidence: '+kind)
        # The owner specified "below", so equality is also rejected.
        if used+reserve>=cap:
            blocked.append(kind+' projected='+str(used+reserve)+' ceiling='+str(cap))
    if blocked:
        raise ValueError('absolute owner capacity ceiling blocks preparation: '+', '.join(blocked))


def admission(evidence,seconds):
    # Existing evidence-expiry contract is retained, including the complete
    # reviewed window. Never fabricate a fresh observation.
    owner_gate(evidence,monotonic()+seconds)
    absolute_capacity(evidence,STORAGE_RESERVE,EGRESS_CAP)
    if evidence['storage_upper_bytes']+STORAGE_RESERVE>evidence['storage_allowance_bytes']:
        raise ValueError('changed-layer storage reserve unavailable')
    if evidence['egress_upper_bytes']+EGRESS_CAP>evidence['egress_allowance_bytes']:
        raise ValueError('changed-layer egress reserve unavailable')


def authorized_duration(evidence,now):
    # Full 1800 seconds cannot fit a 30-minute evidence window once time
    # has elapsed. Use only the remaining reviewed window, never extend it.
    observed=datetime.fromisoformat(evidence['observed_utc'])
    if observed.tzinfo is None or not now-timedelta(minutes=15)<=observed<=now:
        raise ValueError('owner dashboard evidence expired')
    seconds=min(TIMEOUT,int((observed+timedelta(minutes=30)-now).total_seconds())-90)
    if seconds<900:
        raise ValueError('remaining reviewed window too short for preparation')
    return seconds


def bill(w,initial=None):
    s=w.billing.summary(cycle='2026-12')
    m,b=s.metered_cost,s.billed_cost
    if any(type(x) is not Decimal or not x.is_finite() for x in (m,b)) or m<0 or b!=0 or max(m,Decimal('1.61507752'))+7>30:
        raise ValueError('authenticated spending gate failed')
    if initial is not None and (m<initial or m-initial>CREDIT):
        raise ValueError('actual gross meter outside authorization')
    return m


def spending_reservation(evidence,rates):
    """Conservative full-window exposure, including potentially unmetered CPU.

    Compute credits do not pay for storage or egress. Require documented
    included allowances to cover the entire reserved footprint, including
    incomplete publication. Reject paid overage even if compute credits remain.
    """
    cpu,ram=rates_per_second(rates)
    estimate=TIMEOUT*(8*cpu+64*ram)
    if estimate>CREDIT/2:
        raise ValueError('worst-case compute exceeds half of authorization')
    exposures=[]
    for kind,quantity,rate_key in (
            ('storage',STORAGE_RESERVE,'volume_storage_gib_month_cost'),
            ('egress',EGRESS_CAP,'egress_gib_cost')):
        rate=rates.get(rate_key)
        if type(rate) is not Decimal or not rate.is_finite() or rate<=0:
            raise ValueError('missing authenticated ancillary rate: '+rate_key)
        used=evidence.get(kind+'_upper_bytes')
        allowance=evidence.get(kind+'_allowance_bytes')
        if (type(used) is not int or used<0 or type(allowance) is not int or
            allowance!=1024*GIB):
            raise ValueError('missing reviewed included allowance: '+kind)
        excess=max(0,used+quantity-allowance)
        # Full-month storage bound (not a prorated guess); egress per GiB.
        exposure=Decimal(excess)/GIB*rate
        if excess or exposure!=0:
            raise ValueError('paid ancillary exposure not authorized: '+kind)
        exposures.append(exposure)
    return estimate+sum(exposures,Decimal(0))


def check_reservation(w,initial,reserved):
    """Retain the full conservative ceiling until final observed reconciliation.

    Never credit elapsed time against an eventually consistent meter. This
    deliberately double-reserves already-metered compute if attribution is
    unavailable; it cannot grant additional spending authority.
    """
    if (type(initial) is not Decimal or not initial.is_finite() or initial<0 or
        type(reserved) is not Decimal or not reserved.is_finite() or
        not 0<reserved<=CREDIT/2):
        raise ValueError('invalid combined spending reservation')
    current=bill(w,initial)
    if current-initial+reserved>CREDIT:
        raise ValueError('observed expenditure plus reserved exposure exceeds attempt cap')
    if max(current,Decimal('1.61507752'))+Decimal(7)+reserved>Decimal(30):
        raise ValueError('combined reservation exceeds conservative monthly cap')
    return current


def reconcile_attempt(modal,w,initial,reserved):
    """Read-only final observation, even after a marker/create/producer error.

    Billing is queried even if termination/inventory verification fails.
    No claim of invoice settlement: delayed charges still require observation.
    """
    try:
        try:
            verify_idle()
            if list(modal.Sandbox.list()):
                raise ValueError('active or ambiguous sandbox inventory at reconciliation')
        finally:
            current=check_reservation(w,initial,reserved)
            print('FINAL_AUTHENTICATED_METER_OBSERVED_USD='+str(current)+
                  ' BILLED_USD=0 ATTEMPT_OBSERVED_DELTA_USD='+str(current-initial),flush=True)
    except BaseException:
        print('FINAL_RECONCILIATION_UNVERIFIED_OR_REJECTED; NO_RETRY_OR_RECOVERY',flush=True)
        raise
    print('FINAL_BILLING_AND_IDLE_OBSERVATION_PASS; NOT_SETTLED_INVOICE',flush=True)


def put_once(vol,key,data,cap):
    if not isinstance(data,bytes) or not 0<len(data)<=cap:
        raise ValueError('bounded controller write rejected')
    with vol.batch_upload(force=False) as b:
        b.put_file(io.BytesIO(data),'/'+key)
    if read_bounded(vol,key,len(data))!=data:
        raise ValueError('controller readback differs')



def complete_publication(vol,w,initial,ident,seal,total,end):
    """Publish completion only after the authenticated spending gate.

    The already immutable payload/manifest remain forensic evidence on
    failure. A completion receipt is not restore or compilation admission.
    """
    remaining(end)
    bill(w,initial)
    remaining(end)
    put_once(vol,CONTROL+'result.json',encode({'generation':GEN,'identity':ident,
             'manifest_sha256':seal,'verified_bytes':total,'source_restore_verified':False}),8192)
    remaining(end)
    print('ACTUAL_PERSISTENT_LAYER_REMOTE_READBACK_PASS bytes='+str(total),flush=True)
    print('FULL_RESTORED_ORIGINAL_VERIFICATION_REQUIRED; NO_COMPILE_ADMISSION',flush=True)


def absent(vol,key):
    from modal.exception import NotFoundError
    try:
        if next(iter(vol.iterdir(key,recursive=False)),None) is not None:
            raise FileExistsError('single-use generation already present')
    except (NotFoundError,FileNotFoundError):
        pass


def text_exec(sb,args,end,cap=1024**2):
    # Merge diagnostics at the process boundary, without interpolating
    # arguments into shell source. Binary export uses its separate path.
    p=sb.exec('/bin/sh','-c','exec "$@" 2>&1','andarium-exec',*args,
              timeout=remaining(end))
    chunks=[]
    n=0
    for part in p.stdout:
        remaining(end)
        if not isinstance(part,str):
            raise ValueError('unexpected guest receipt type')
        n+=len(part.encode())
        if n>cap:
            raise ValueError('guest receipt exceeds bound')
        chunks.append(part)
    code=p.wait()
    output=''.join(chunks)
    if code!=0:
        # Retain the bounded original output before raising, including
        # stdout phase markers and the actual guest exception.
        print('GUEST_COMMAND_EXIT='+str(code),flush=True)
        print(output,flush=True)
        raise RuntimeError('guest command failed with exit '+str(code))
    remaining(end)
    return output


def binary_exec(sb,args,end,size):
    p=sb.exec(*args,timeout=remaining(end),text=False)
    n=0
    for b in p.stdout:
        remaining(end)
        if not isinstance(b,bytes) or len(b)>size-n:
            raise ValueError('guest binary stream exceeds reservation')
        n+=len(b)
        if b:
            yield b
    if p.wait()!=0 or n!=size:
        raise ValueError('guest binary stream incomplete')
    remaining(end)


def preparation_window(end,publish_seconds):
    """Reserve publication time on the controller's original absolute clock."""
    if type(publish_seconds) is not int or publish_seconds<=0:
        raise ValueError('invalid publication time reservation')
    phase_end=end-publish_seconds
    seconds=remaining(phase_end)
    if seconds<600:
        raise ValueError('measured persistence rate leaves inadequate preparation time')
    return phase_end,seconds


class Stream(io.RawIOBase):
    def __init__(self,blocks):
        self.blocks=iter(blocks)
        self.pending=memoryview(b'')
    def readable(self): return True
    def readinto(self,buffer):
        if not len(buffer): return 0
        if not self.pending:
            try: self.pending=memoryview(next(self.blocks))
            except StopIteration: return 0
        n=min(len(buffer),len(self.pending))
        buffer[:n]=self.pending[:n]
        self.pending=self.pending[n:]
        return n


class CappedStore(ModalVolumeStore):
    def __init__(self,vol):
        super().__init__(vol)
        self.used=0
    def put_once(self,path,data):
        if not path.startswith(prefix(GEN)) or len(data)+4096>REMOTE_CAP-self.used:
            raise ValueError('external changed-layer writer exceeded reservation')
        self.used+=len(data)+4096
        super().put_once(path,data)
    def read(self,path):
        if not path.startswith(prefix(GEN)):
            raise ValueError('external changed-layer read scope')
        return super().read(path)


def stage_tools(sb,end):
    # Only reviewed Python source modules + exact host shell, not repository
    # data or credentials. Copy separately using documented file API.
    here=Path(__file__).resolve().parent
    names=('modal_prepare_guest.py','modal_isolated_prepare.py','modal_changed_layer.py',
           'modal_checkpoint_transaction.py','modal_checkpoint_transport.py','modal_checkpoint_stage.py',
           'modal_clean_host_root.py','modal_dependency_ingress.py','modal_existing_input_evidence.py',
           'modal_retained_prepare.py','modal_offline_repo.py','modal_offline_producer.py',
           'modal_offline_kernel.py','modal_offline_host.sh','modal_auxiliary_pack.py',
           'modal_restored_base_verify.py','modal_vm_qualification.py','modal_qualification_budget.py',
           'modal_companion_sources.py','modal_auxiliary_materialize.py',
           'modal_qualification_admission.py')
    used=0
    for name in names:
        p=here/name
        if p.is_symlink() or not p.is_file():
            raise ValueError('reviewed source module unavailable')
        raw=p.read_bytes()
        used+=len(raw)
        if used>TOOLS_CAP:
            raise ValueError('guest source transport exceeds cap')
        remaining(end)
        sb.filesystem.copy_from_local(p,'/andarium-tools/'+name)
        got=text_exec(sb,['sha256sum','/andarium-tools/'+name],end,256).split()[0]
        if got!=hashlib.sha256(raw).hexdigest():
            raise ValueError('guest source hash mismatch')
    print('ACTUAL_GUEST_SOURCE_BYTES_VERIFIED='+str(used),flush=True)


def verify_idle():
    if json.loads(subprocess.check_output(['modal','container','list','--env','main','--json'],timeout=30,text=True))!=[]:
        raise ValueError('active containers')


def run():
    # Fail closed before importing Modal or invoking any provider API.
    evidence=load_authorization(Path(__file__).resolve().parent.parent,os.environ)
    admission(evidence,1)
    authorized_duration(evidence,datetime.now(timezone.utc))
    if shutil.disk_usage(tempfile.gettempdir()).free<SIZE+GIB:
        raise ValueError('external runner cannot hold bounded layer plus reserve')
    import modal
    if importlib.metadata.version('modal')!='1.6.4':
        raise ValueError('reviewed SDK drift')
    w=modal.Workspace.from_context(); w.hydrate()
    if w.name!='seanemcee':
        raise ValueError('workspace mismatch')
    app=inspect_provider(modal)
    verify_idle()
    initial=bill(w)
    reserved=spending_reservation(evidence,w.billing.rates())
    # The finally spans all operations after the initial reservation, even
    # marker write/readback failure and ambiguous create with no handle.
    try:
        receipt_pins,end=execute_attempt(modal,w,app,evidence,initial,reserved)
    finally:
        reconcile_attempt(modal,w,initial,reserved)
    remaining(end)
    print('RECOVERY_RECEIPT_PINS='+encode(receipt_pins).decode().strip(),flush=True)


def execute_attempt(modal,w,app,evidence,initial,reserved):
    estimate=reserved  # ancillary paid exposure must be zero
    check_reservation(w,initial,reserved)
    vol=modal.Volume.from_name(VOLUME,environment_name='main',create_if_missing=False)
    pins(read_bounded(vol,MANIFEST,CAP))
    old=json.loads(read_bounded(vol,'andarium-snapshot/snapshot_verified.json',4096))
    if old.get('image_id')!=SNAPSHOT or old.get('manifest_projects_verified_before_snapshot')!=1239:
        raise ValueError('original snapshot receipt differs')
    verify_receipts(lambda key,limit:read_bounded(vol,ROOT+key,limit))
    if hashlib.sha256(read_bounded(vol,ROOT_PREFIX+'manifest.json',1024**2)).hexdigest()!=ROOT_SEAL:
        raise ValueError('retained root receipt mismatch')
    verify_prior_attempts(lambda key,cap:read_bounded(vol,key,cap),
                          lambda vm:modal.Sandbox.from_id(vm).poll())
    print('BOTH_PRIOR_ATTEMPTS_PRESERVED_AND_TERMINATED',flush=True)
    absent(vol,CONTROL)
    absent(vol,prefix(GEN))
    root=modal.Image.from_id(ROOT_IMAGE)
    snapshot=modal.Image.from_id(SNAPSHOT)
    if root.object_id!=ROOT_IMAGE or snapshot.object_id!=SNAPSHOT:
        raise ValueError('pinned image identity mismatch')
    duration=authorized_duration(evidence,datetime.now(timezone.utc))
    admission(evidence,duration+60)
    verify_idle()
    if spending_reservation(evidence,w.billing.rates())!=reserved:
        raise ValueError('authenticated exposure changed before attempt marker')
    check_reservation(w,initial,reserved)
    admission(evidence,duration+60)
    # Marker is written before create; no automatic retry on any failure.
    attempt_raw=encode({'source':os.environ['GITHUB_SHA'],
             'snapshot':SNAPSHOT,'root':ROOT_IMAGE,'timeout':duration,'max_credit_usd':'3',
             'layer_bytes':SIZE,'generation':GEN,'compute_ceiling_usd':str(estimate)})
    put_once(vol,CONTROL+'attempt.json',attempt_raw,4096)
    verify_idle()
    if spending_reservation(evidence,w.billing.rates())!=reserved:
        raise ValueError('authenticated exposure changed before allocation')
    check_reservation(w,initial,reserved)
    admission(evidence,duration+30)
    print('SINGLE_PREPARATION_ADMISSION_PASS compute_ceiling='+str(estimate)+' provider_timeout='+str(duration),flush=True)
    sb=None
    end=monotonic()+duration
    try:
        sb=modal.Sandbox.create('sleep','infinity',app=app,image=root,
             name='andarium-'+NEXT_KEY,cpu=(8,8),memory=(65536,65536),
             runtime='vm',timeout=duration,block_network=True,
             volumes={'/retained':vol.with_mount_options(read_only=True)},secrets=[])
        print('SINGLE_PREPARATION_VM_ID='+sb.object_id,flush=True)
        sb.mount_image('/base-source',snapshot)
        stage_tools(sb,end)
        preflight_end=min(end,monotonic()+240)
        print(text_exec(sb,['python3','-B','/andarium-tools/modal_prepare_guest.py','preflight',
                           '--seconds',str(remaining(preflight_end))],preflight_end),flush=True)
        # Actual new runtime throughput probe, not a repeat of any prior
        # dependency transfer or separate recovery VM. All output bytes bounded.
        t=monotonic()
        sample=b''.join(binary_exec(sb,['head','-c',str(PROBE_BYTES),'/dev/urandom'],end,PROBE_BYTES))
        guest_rate=PROBE_BYTES/max(.001,monotonic()-t)
        check_reservation(w,initial,reserved)
        remaining(end)
        t=monotonic()
        with vol.batch_upload(force=False) as b:
            b.put_file(io.BytesIO(sample),'/'+CONTROL+'rate-probe.bin')
        upload_rate=PROBE_BYTES/max(.001,monotonic()-t)
        remaining(end)
        t=monotonic()
        if read_bounded(vol,CONTROL+'rate-probe.bin',PROBE_BYTES)!=sample:
            raise ValueError('actual persistence rate probe readback differs')
        download_rate=PROBE_BYTES/max(.001,monotonic()-t)
        # Conservative observed planning rates, not a provider SLA. If the
        # entire fixed layer cannot stream, upload and verify in time, stop.
        rates=[max(1,int(x/2)) for x in (guest_rate,upload_rate,download_rate)]
        # publish() reads each uploaded chunk back; verified_chunks() reads
        # the complete generation independently a second time.
        publish_seconds=sum((SIZE+r-1)//r for r in (*rates,rates[2]))+120
        print('ACTUAL_RUNTIME_RATES_BPS='+json.dumps(rates)+' PUBLISH_RESERVATION_SECONDS='+str(publish_seconds),flush=True)
        preparation_window(end,publish_seconds)
        check_reservation(w,initial,reserved)
        phase_end,seconds=preparation_window(end,publish_seconds)
        prepared=text_exec(sb,['python3','-B','/andarium-tools/modal_prepare_guest.py','prepare',
                              '--seconds',str(seconds)],phase_end,8*1024**2)
        print(prepared,flush=True)
        lines=[x.removeprefix('FINAL_DETACHED_IDENTITY=') for x in prepared.splitlines()
               if x.startswith('FINAL_DETACHED_IDENTITY=')]
        if len(lines)!=1:
            raise ValueError('missing exact prepared layer identity')
        ident=json.loads(lines[0]); identity(ident)
        if ident.get('phase')!='source-prepared':
            raise ValueError('wrong prepared phase')
        check_reservation(w,initial,reserved)
        # Export only the detached fixed layer, never the full Android tree.
        # Store locally first so full digest is verified before remote manifest.
        with tempfile.TemporaryDirectory(prefix='andarium-layer-') as tmp:
            p=Path(tmp)/'changed.ext4'
            h=hashlib.sha256()
            with p.open('xb') as f:
                for block in binary_exec(sb,['cat',str(IMAGE)],end,SIZE):
                    if f.write(block)!=len(block): raise OSError('short layer write')
                    h.update(block)
            if p.stat().st_size!=SIZE or h.hexdigest()!=ident['prepared_source_sha256']:
                raise ValueError('exported layer identity mismatch')
            sb.terminate(wait=True)
            if sb.poll() is None: raise RuntimeError('termination unverified')
            print('SINGLE_PREPARATION_VM_TERMINATED',flush=True)
            check_reservation(w,initial,reserved)
            store=DeadlineStore(CappedStore(vol),end)
            with p.open('rb') as f:
                seal=publish(store,GEN,ident,f,SIZE,REMOTE_CAP)
            # Full independent readback in verified_chunks (not local cache).
            total=0
            full=hashlib.sha256()
            for block in verified_chunks(store,GEN,ident,seal,SIZE):
                total+=len(block); full.update(block)
            if total!=SIZE or full.hexdigest()!=ident['prepared_source_sha256']:
                raise ValueError('independent persistent layer readback mismatch')
            check_reservation(w,initial,reserved)
            complete_publication(vol,w,initial,ident,seal,total,end)
            # Pin both independently read-back receipts in the successful
            # Actions job log. Candidate storage is not the source of trust.
            result_raw=read_bounded(vol,CONTROL+'result.json',8192)
            expected=encode({'generation':GEN,'identity':ident,
                'manifest_sha256':seal,'verified_bytes':total,'source_restore_verified':False})
            if result_raw!=expected:
                raise ValueError('completion evidence changed after publication')
            remaining(end)
            return {'source':os.environ['GITHUB_SHA'],
                'generation':GEN,'attempt_sha256':hashlib.sha256(attempt_raw).hexdigest(),
                'result_sha256':hashlib.sha256(result_raw).hexdigest()},end
    finally:
        if sb is not None and sb.poll() is None:
            sb.terminate(wait=True)
            if sb.poll() is None:
                raise RuntimeError('provider termination unverified')
            print('SINGLE_PREPARATION_VM_TERMINATED_AFTER_FAILURE',flush=True)


if __name__=='__main__':
    if sys.argv[1:]!=['--next-once']:
        raise SystemExit('new explicit single-use workflow admission required; old approvals consumed')
    # GNU timeout sends TERM before its hard kill. Unwind through cleanup
    # and reconciliation when possible; hard termination remains unverified.
    def interrupted(signum,frame):
        raise SystemExit('preparation interrupted; reconciliation required')
    signal.signal(signal.SIGTERM,interrupted)
    run()
