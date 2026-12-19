"""Authenticated provider adapter and single-use compact transaction state.

No Sandbox.create, CLI, or workflow trigger. Requires a separately reviewed
authorization-only commit before any write. The caller must independently
qualify provider topology, wire-byte accounting and runtime hard deadlines.
"""
from datetime import datetime, timezone, timedelta
from decimal import Decimal
import importlib.metadata
import json
import os
from pathlib import Path
import re
import subprocess
from time import monotonic

from modal_checkpoint_transport import prefix, CHUNK, MANIFEST_CAP
from modal_compact_topology import CompactCapacity, CONTROL_RESERVE
from modal_compact_completion import admit, attempt_receipt, complete, control, make_window, window_dashboard
from modal_compact_runtime import single_volume_mount
from modal_changed_layer import remaining, GIB
from modal_dependency_ingress import owner_gate
from modal_qualification_admission import check_event, rates_per_second
from modal_vm_qualification import inspect_provider, VOLUME
from modal_prepare_once import (bill, check_reservation,
    verify_idle, put_once, absent, authorized_duration)
from modal_next_preparation_admission import verify_prior_attempts
from modal_existing_input_evidence import SNAPSHOT, MANIFEST, CAP, pins, read_bounded
from modal_retained_prepare import verify_receipts, ROOT
from modal_clean_host_root import PREFIX as ROOT_PREFIX
from modal_isolated_prepare import ROOT_SEAL
from modal_qualification_admission import ROOT_IMAGE
import hashlib
from modal_compact_credit_budget import (make_proof as make_credit_proof, recheck as recheck_credit,
    validate_proof as validate_credit_proof, number as credit_number, MAX_PROVIDER_SECONDS)

from modal_compact_completion import (CONSUMED_GEN, RETRY_GEN, THIRD_GEN, FOURTH_GEN, FIFTH_GEN, SIXTH_GEN,
    SIXTH_MONTHLY_CEILING, SIXTH_COMBINED_RESERVE, SIXTH_GROSS_FLOOR, check_sixth_dashboard)

APPROVAL='docs/modal-compact-sixth-authorization.json'
GEN=SIXTH_GEN
FAILED_SOURCE='e94e6fbae1ea523571ede427d2355dd4ab328a44'
FAILED_VM='sb-01M91JG2G3JEJ19EA63KX1JDVD'
FAILED_ATTEMPT_SHA='60b3e59528f019269f5b869c2700731ddefcb9b939b2e088374d22ce81b65e33'
FAILED_RECORDS=('docs/modal-compact-next-authorization.json','docs/modal-compact-activation-decision.json')
SECOND_FAILED_SOURCE='c2db9b895742f740f0a4b8e6e550a5e4f269b5d5'
SECOND_FAILED_VM='sb-01M91N47TMDDPF12HEHXAZ0N9W'
SECOND_FAILED_ATTEMPT_SHA='52fcec8b1e2afa18f44cba4586d3e2711f8506cce5a0a90896808787641060fe'
SECOND_FAILED_RECORDS=('docs/modal-compact-retry-authorization.json','docs/modal-compact-retry-activation-decision.json')
THIRD_FAILED_SOURCE='c1664a16376a14c59c067bc361ba7a4f66ae0f99'
THIRD_FAILED_VM='sb-01M91PBZMH9WXFVP8XZ2VY89HW'
THIRD_FAILED_ATTEMPT_SHA='15eebe61d9f7cb8bb0543e3d028730ec071691641c7c0ce31b8bcea149c12293'
THIRD_FAILED_RECORDS=('docs/modal-compact-third-authorization.json','docs/modal-compact-third-activation-decision.json')
FOURTH_FAILED_SOURCE='98c70016ea68561105f7c0ef0d4ca0b67e896c4d'
FOURTH_FAILED_VM='sb-01M91QYV3834PRGAEQ162X11A7'
FOURTH_FAILED_ATTEMPT_SHA='8b8e5c687d272d6f3e449f078f3140492fb866f227958b68aac717907106bb63'
FOURTH_FAILED_RECORDS=('docs/modal-compact-fourth-authorization.json','docs/modal-compact-fourth-activation-decision.json')
FIFTH_FAILED_SOURCE='9112cfa2bca4cb6f45c5919ce449dcad9e7ca393'
FIFTH_FAILED_VM='sb-01M91TR5A4K9H392VGQQQEWKWG'
FIFTH_FAILED_ATTEMPT_SHA='c9ff7307ab562f8834452c3ae558b741d067bc48c65a02fadc17796f0781f999'
FIFTH_FAILED_RECORDS=('docs/modal-compact-fifth-authorization.json','docs/modal-compact-fifth-activation-decision.json')
FAILED_OWNER_RECORDS=((FAILED_SOURCE,FAILED_RECORDS),(SECOND_FAILED_SOURCE,SECOND_FAILED_RECORDS),(THIRD_FAILED_SOURCE,THIRD_FAILED_RECORDS),(FOURTH_FAILED_SOURCE,FOURTH_FAILED_RECORDS),(FIFTH_FAILED_SOURCE,FIFTH_FAILED_RECORDS))

def verify_consumed_source(root,source):
    def git(*args):
        return subprocess.check_output(['git','-C',str(root),*args],timeout=15)
    if source in {failed for failed,_ in FAILED_OWNER_RECORDS}:
        raise ValueError('consumed compact preparation cannot be replayed')
    for failed,records in FAILED_OWNER_RECORDS:
        git('merge-base','--is-ancestor',failed,source)
        if git('diff','--name-only',failed,source,'--',*records):
            raise ValueError('consumed compact authorization or decision changed')

def verify_failed_attempt(modal,volume,read):
    # Current exact terminal handle and immutable prior receipt are required,
    # not inferred from an earlier successful idle check or zero billed cost.
    handle=modal.Sandbox.from_id(FAILED_VM)
    status=handle.poll()
    if handle.object_id!=FAILED_VM or type(status) is not int or status!=137:
        raise ValueError('failed compact writer termination differs')
    raw=read(control(CONSUMED_GEN)+'attempt.json',4096)
    if not isinstance(raw,bytes) or not 0<len(raw)<=4096 or hashlib.sha256(raw).hexdigest()!=FAILED_ATTEMPT_SHA:
        raise ValueError('consumed compact attempt receipt seal differs')
    absent(volume,control(CONSUMED_GEN)+'result.json')
    absent(volume,prefix(CONSUMED_GEN)+'manifest.json')

def verify_failed_attempts(modal,volume,read):
    # Both consumed generations remain immutable, not recovery candidates.
    verify_failed_attempt(modal,volume,read)
    handle=modal.Sandbox.from_id(SECOND_FAILED_VM)
    status=handle.poll()
    if handle.object_id!=SECOND_FAILED_VM or type(status) is not int or status!=137:
        raise ValueError('second failed compact writer termination differs')
    raw=read(control(RETRY_GEN)+'attempt.json',4096)
    if not isinstance(raw,bytes) or not 0<len(raw)<=4096 or hashlib.sha256(raw).hexdigest()!=SECOND_FAILED_ATTEMPT_SHA:
        raise ValueError('second consumed compact attempt receipt seal differs')
    absent(volume,control(RETRY_GEN)+'result.json')
    absent(volume,prefix(RETRY_GEN)+'manifest.json')


def verify_all_failed_attempts(modal,volume,read):
    # Preserve the two-attempt diagnostic contract and bind the third
    # consumed generation to its independently authenticated terminal seal.
    verify_failed_attempts(modal,volume,read)
    handle=modal.Sandbox.from_id(THIRD_FAILED_VM)
    status=handle.poll()
    if handle.object_id!=THIRD_FAILED_VM or type(status) is not int or status!=137:
        raise ValueError('third failed compact writer termination differs')
    raw=read(control(THIRD_GEN)+'attempt.json',4096)
    if not isinstance(raw,bytes) or not 0<len(raw)<=4096 or hashlib.sha256(raw).hexdigest()!=THIRD_FAILED_ATTEMPT_SHA:
        raise ValueError('third consumed compact attempt receipt seal differs')
    absent(volume,control(THIRD_GEN)+'result.json')
    absent(volume,prefix(THIRD_GEN)+'manifest.json')


def verify_four_failed_attempts(modal,volume,read):
    # Keep historical diagnostic functions stable; require the additional
    # authenticated receipt before any new production claim or acceptance.
    verify_all_failed_attempts(modal,volume,read)
    handle=modal.Sandbox.from_id(FOURTH_FAILED_VM)
    status=handle.poll()
    if handle.object_id!=FOURTH_FAILED_VM or type(status) is not int or status!=137:
        raise ValueError('fourth failed compact writer termination differs')
    raw=read(control(FOURTH_GEN)+'attempt.json',4096)
    if not isinstance(raw,bytes) or not 0<len(raw)<=4096 or hashlib.sha256(raw).hexdigest()!=FOURTH_FAILED_ATTEMPT_SHA:
        raise ValueError('fourth consumed compact attempt receipt seal differs')
    absent(volume,control(FOURTH_GEN)+'result.json')
    absent(volume,prefix(FOURTH_GEN)+'manifest.json')


def verify_five_failed_attempts(modal,volume,read):
    verify_four_failed_attempts(modal,volume,read)
    handle=modal.Sandbox.from_id(FIFTH_FAILED_VM)
    status=handle.poll()
    if handle.object_id!=FIFTH_FAILED_VM or type(status) is not int or status!=137:
        raise ValueError('fifth failed compact writer termination differs')
    raw=read(control(FIFTH_GEN)+'attempt.json',4096)
    if not isinstance(raw,bytes) or not 0<len(raw)<=4096 or hashlib.sha256(raw).hexdigest()!=FIFTH_FAILED_ATTEMPT_SHA:
        raise ValueError('fifth consumed compact attempt receipt seal differs')
    absent(volume,control(FIFTH_GEN)+'result.json')
    absent(volume,prefix(FIFTH_GEN)+'manifest.json')


SHA=re.compile(r'[0-9a-f]{40}')

def reviewed_approval(root,env):
    """New authorization only; old raw approval cannot authorize compact."""
    check_event(env)
    root=Path(root).resolve(strict=True)
    # Preserve the original approval validator's input contract. Only the
    # separate correction record requires the additional exact push proof.
    current=env.get('GITHUB_SHA','')
    from modal_sixth_rejected_submission import authorization_path,CORRECTION
    selected=APPROVAL
    corrected=root/CORRECTION
    if corrected.exists() or corrected.is_symlink():
        from modal_writable_push_route import push_delta
        current,push_parent,changes=push_delta(root,env)
        selected=authorization_path(root,current,push_parent,changes)
    path=root/selected
    if not SHA.fullmatch(current) or path.is_symlink() or not path.is_file() or path.resolve(strict=True)!=path or not 0<path.stat().st_size<=4096:
        raise ValueError('separate compact authorization missing')
    raw=path.read_bytes()
    doc=json.loads(raw)
    if not isinstance(doc,dict) or set(doc)!={'schema','reviewed_source','generation','volume_id','authorized_vm_count',
        'max_seconds','max_credit_usd','out_of_pocket_limit_usd','capacity','dashboard'}:
        raise ValueError('invalid compact authorization')
    for k,v in {'schema':1,'authorized_vm_count':1,'max_seconds':MAX_PROVIDER_SECONDS,'max_credit_usd':2,'out_of_pocket_limit_usd':0}.items():
        if type(doc[k]) is not int or doc[k]!=v:
            raise ValueError('compact approval differs: '+k)
    parent=doc['reviewed_source']
    if doc['generation']!=GEN or not isinstance(parent,str) or not SHA.fullmatch(parent) or not isinstance(doc['volume_id'],str) or not re.fullmatch(r'vo-[A-Za-z0-9]+',doc['volume_id']):
        raise ValueError('exact compact source/generation/Volume required')
    def git(*args):
        return subprocess.check_output(['git','-C',str(root),*args],timeout=15)
    if (git('rev-parse','HEAD').decode().strip()!=current or
        git('rev-list','--parents','-n','1',current).decode().split()!=[current,parent] or
        git('diff-tree','--no-commit-id','--name-status','-r',current).decode().splitlines()!=['A\t'+selected] or
        git('show',current+':'+selected)!=raw or git('diff','--name-only','HEAD','--')):
        raise ValueError('compact approval must be sole addition to reviewed source')
    fields=doc['capacity']
    if not isinstance(fields,dict) or set(fields)!={'encoded_cap','storage_used','outstanding_storage','egress_used','outstanding_egress'}:
        raise ValueError('explicit compact capacity evidence missing')
    plan=CompactCapacity(**fields).validate()
    check_sixth_dashboard(doc['dashboard'])
    return doc,plan,current


class ControlBudget:
    """Shared conservative application-byte reservation, never a wire quota."""
    def __init__(self):
        self.left=CONTROL_RESERVE
    def charge(self,count):
        if type(count) is not int or not 0<count<=self.left:
            raise ValueError('compact control reservation exhausted')
        self.left-=count


class ProviderReader:
    """Only scoped immutable payload and tiny control objects. Shared cap.

    Counts bytes returned by SDK, not HTTP framing, retries or billing.
    """
    def __init__(self,volume,generation,plan,deadline,*,budget=None):
        self.volume=volume;self.root=prefix(generation);self.control=control(generation)
        self.payload_left=plan.remote_bytes
        self.budget=ControlBudget() if budget is None else budget
        self.deadline=deadline

    def read(self,path):
        name=path.removeprefix(self.root)
        if not path.startswith(self.root) or (name not in ('attempt.json','manifest.json') and not re.fullmatch(r'[0-9]{8}\.bin',name)):
            raise ValueError('unreviewed compact object path')
        cap=MANIFEST_CAP if name in ('attempt.json','manifest.json') else CHUNK
        total=0
        remaining(self.deadline)
        for block in self.volume.read_file(path):
            remaining(self.deadline)
            if not isinstance(block,bytes) or len(block)>min(cap-total,self.payload_left):
                raise ValueError('external compact payload cap exceeded')
            total+=len(block);self.payload_left-=len(block)
            yield block
        remaining(self.deadline)

    def read_control(self,path,cap):
        if path not in (self.control+'attempt.json',self.control+'result.json') or type(cap) is not int or not 0<cap<=8192:
            raise ValueError('unreviewed compact control path')
        self.budget.charge(cap)
        data=bytearray()
        remaining(self.deadline)
        for block in self.volume.read_file(path):
            remaining(self.deadline)
            if not isinstance(block,bytes) or len(block)>cap-len(data):
                raise ValueError('external compact control cap exceeded')
            data.extend(block)
        remaining(self.deadline)
        if not data:raise ValueError('empty control receipt')
        return bytes(data)


def compute_reserve(rates):
    cpu,ram=rates_per_second(rates)
    for key in ('egress_gib_cost','volume_storage_gib_month_cost'):
        value=rates.get(key)
        if type(value) is not Decimal or not value.is_finite() or value<=0:
            raise ValueError('missing authenticated ancillary rate')
    estimate=1800*(8*cpu+64*ram)
    if not 0<estimate<=Decimal('1.5'):
        raise ValueError('compact compute exposure exceeds reserve')
    return estimate


# Preserve the original USD7 exposure and three separately consumed
# USD1 runtime qualifications. The routing-only failure allocated nothing.
# Keep the entire new USD3 allowance reserved rather than crediting elapsed
# time or assuming the zero observed deltas are settled invoices.
PRIOR_COMPACT_EXPOSURE=Decimal('25') # includes all five entire consumed USD3 attempts
COMPACT_ATTEMPT_CREDIT=Decimal('3')


def check_compact_reservation(workspace,initial,reserved):
    current=check_reservation(workspace,initial,reserved)
    if PRIOR_COMPACT_EXPOSURE+COMPACT_ATTEMPT_CREDIT!=SIXTH_COMBINED_RESERVE or max(current,SIXTH_GROSS_FLOOR)+SIXTH_COMBINED_RESERVE>SIXTH_MONTHLY_CEILING:
        raise ValueError('compact monthly exposure including consumed qualifications exceeds cap')
    return current


def reconcile_compact(modal,workspace,initial,reserved):
    """Recheck the same stronger reserve even when runtime inventory fails."""
    try:
        try:
            verify_idle()
            if list(modal.Sandbox.list()):
                raise ValueError('active or ambiguous sandbox inventory at reconciliation')
        finally:
            current=check_compact_reservation(workspace,initial,reserved)
            print('FINAL_AUTHENTICATED_METER_OBSERVED_USD='+str(current)+
                  ' BILLED_USD=0 ATTEMPT_OBSERVED_DELTA_USD='+str(current-initial),flush=True)
    except BaseException:
        print('FINAL_RECONCILIATION_UNVERIFIED_OR_REJECTED; NO_RETRY_OR_RECOVERY',flush=True)
        raise
    print('FINAL_BILLING_AND_IDLE_OBSERVATION_PASS; NOT_SETTLED_INVOICE',flush=True)


# The exact existing Volume was authenticated in read-only workflow 47426865569.
REVIEWED_VOLUME_ID='vo-qMUpcfTdKql3qArt9rksTX'


def check_preparation_window(evidence,duration,now):
    """Initial evidence fresh; no expiry extension or automatic refresh."""
    if type(duration) is not int or not 900<=duration<=1800:
        raise ValueError('invalid reviewed preparation duration')
    make_window(evidence,now,now+timedelta(seconds=duration))
    return duration


def verify_runtime_bindings(modal,volume,readonly,writable,read):
    """Reconcile accepted historical qualifications with current Volume.

    Manifest only; no duplicate full payload readback and no provider write.
    The aggregate transfer gate is independent of this prerequisite.
    """
    from modal_authenticated_recovery import READONLY_VM,WRITABLE_VM
    from modal_writable_runtime_retry import FAILED_VM,FAILED_GEN,CONSUMED_GEN
    from modal_source_prep_admission_evidence import verify_retained_manifest
    if volume.object_id!=REVIEWED_VOLUME_ID:
        raise ValueError('preparation Volume differs from authenticated inventory')
    if (readonly.get('sandbox_id')!=READONLY_VM or readonly.get('readonly_mount') is not True or
        readonly.get('terminated') is not True or writable.get('sandbox_id')!=WRITABLE_VM or
        writable.get('effective_writable_mount') is not True or writable.get('terminated') is not True or
        writable.get('independent_recovery') is not True or writable.get('synthetic_only') is not True or
        writable.get('wire_quota_verified') is not False or writable.get('generation')==GEN):
        raise ValueError('runtime prerequisite identity differs')
    for vm in (READONLY_VM,FAILED_VM,WRITABLE_VM):
        handle=modal.Sandbox.from_id(vm)
        if handle.object_id!=vm or type(handle.poll()) is not int:
            raise ValueError('prior qualification termination not authenticated')
    for generation in (FAILED_GEN,CONSUMED_GEN):
        absent(volume,prefix(generation))
    absent(volume,control(GEN))
    absent(volume,prefix(GEN))
    raw=read(prefix(writable['generation'])+'manifest.json',16384)
    verify_retained_manifest(raw,writable)
    verify_five_failed_attempts(modal,volume,read)


def require_runtime_qualification(root=None,env=None):
    """No ambient approval, no provider access; authenticate exact owner records."""
    if root is None or env is None:
        raise ValueError('compact launcher and final workspace admission integration unverified')
    from modal_compact_conditional_admission import conditional_admission
    return conditional_admission(root,env)


class CompactTransaction:
    """One claim, one bound existing writer, one completion; no launch.

    Claim consumes the immutable marker before any future allocation.
    Failure never resets state. The provider adapter is not connected to
    the active workflow until actual runtime and metering are qualified.
    """
    def __init__(self,modal,root,env):
        # Direct construction must never bypass the credential-free gate.
        proof=require_runtime_qualification(root,env)
        doc,plan,source=reviewed_approval(root,env)
        if proof['authorization_sha']!=source:
            raise ValueError('transaction source differs from authenticated admission')
        # The launcher supplies None: authenticate once in this process,
        # before importing the SDK. Direct callers still cannot bypass the
        # full gate, even if they supply an already imported SDK object.
        if modal is None:
            import modal
        self._activation=tuple(sorted(proof.items()))
        # Retain only dispatch identity, never provider or GitHub credentials.
        self._activation_env={k:env[k] for k in ('GITHUB_ACTIONS','GITHUB_REPOSITORY','GITHUB_REF',
            'GITHUB_EVENT_NAME','GITHUB_RUN_ATTEMPT','GITHUB_SHA','GITHUB_EVENT_PATH','GITHUB_RUN_ID',
            'GITHUB_ACTOR','GITHUB_TRIGGERING_ACTOR')}
        self._admitted_plan=plan
        evidence=doc['dashboard']
        start=monotonic()
        now=datetime.now(timezone.utc)
        duration=authorized_duration(evidence,now)
        check_preparation_window(evidence,duration,now)
        if doc['volume_id']!=REVIEWED_VOLUME_ID:
            raise ValueError('authorization Volume differs from authenticated inventory')
        deadline=start+duration
        evidence=make_window(evidence,now,now+timedelta(seconds=duration))
        admit(plan,evidence,deadline,fresh=True)
        # Authenticate the historical actual read-only prerequisite before
        # contacting provider resources. It grants no writable authority.
        from modal_authenticated_recovery import authenticate_readonly_runtime, authenticate_writable_runtime
        self.readonly_runtime=authenticate_readonly_runtime(deadline)
        self.writable_runtime=authenticate_writable_runtime(deadline)
        if importlib.metadata.version('modal')!='1.6.4':
            raise ValueError('reviewed Modal SDK drift')
        self.modal=modal;self.plan=plan;self.source=source;self.evidence=evidence
        from modal_dependency_ingress import encode
        self._window_bytes=encode(evidence)
        self.source_root=Path(root).resolve(strict=True)
        self.duration=duration;self.deadline=deadline
        self.state='reviewed';self.writer_id=None
        self.verify_activation(fresh=True)
        self.workspace=modal.Workspace.from_context();self.workspace.hydrate()
        if self.workspace.name!='seanemcee':
            raise ValueError('workspace identity mismatch')
        self.app=inspect_provider(modal)
        verify_idle()
        self.credit_budget=make_credit_proof(self.workspace.billing.summary(cycle='2026-12'),
            self.workspace.billing.rates(),self.evidence['sha256'])
        self._credit_budget_bytes=encode(self.credit_budget)
        self.initial=credit_number(self.credit_budget['initial']['gross'])
        self.estimate=validate_credit_proof(self.credit_budget,self.evidence['sha256'])
        self.volume=modal.Volume.from_name(VOLUME,environment_name='main',create_if_missing=False)
        self.volume.hydrate()
        self.mounts=single_volume_mount(self.volume,expected_id=doc['volume_id'])
        self.volume_id=doc['volume_id']
        self.control_budget=ControlBudget()
        # Reserve source delivery and bounded guest text outputs within the
        # same application-byte budget. Wire accounting is still unverified.
        self.control_budget.charge(4*1024**2+12*1024**2)
        verify_runtime_bindings(modal,self.volume,self.readonly_runtime,self.writable_runtime,self.retained_read)
        self.check_spending()

    def verify_activation(self,*,fresh):
        from modal_compact_conditional_admission import recheck_admission
        if not hasattr(self,'_activation') or not hasattr(self,'_activation_env'):
            raise ValueError('transaction has no authenticated activation')
        proof=dict(self._activation)
        if proof.get('authorization_sha')!=self.source:
            raise ValueError('transaction source differs from authenticated activation')
        recheck_admission(self.source_root,self._activation_env,proof,fresh=fresh)
        from modal_dependency_ingress import encode
        if self.plan!=self._admitted_plan or encode(self.evidence)!=self._window_bytes:
            raise ValueError('admitted capacity or dashboard window mutated')
        admit(self.plan,self.evidence,self.deadline,fresh=fresh)

    def check_spending(self,*,prospective=None):
        remaining(self.deadline)
        from modal_dependency_ingress import encode
        if encode(self.evidence)!=self._window_bytes:
            raise ValueError('admitted dashboard window mutated')
        admit(self.plan,self.evidence,self.deadline)
        self.check_credit(prospective=(self.state in ('reviewed','claimed') if prospective is None else prospective))

    def check_credit(self,*,prospective=False):
        from modal_dependency_ingress import encode
        check_sixth_dashboard(self.evidence['dashboard'])
        if encode(self.evidence)!=self._window_bytes or encode(self.credit_budget)!=self._credit_budget_bytes or validate_credit_proof(
                self.credit_budget,self.evidence['sha256'])!=self.estimate:
            raise ValueError('immutable admitted credit budget changed')
        return recheck_credit(self.credit_budget,self.workspace.billing.summary(cycle='2026-12'),
            self.workspace.billing.rates(),self.evidence['sha256'],prospective=prospective)

    def reconcile(self):
        # Read billing even if terminal/exclusive inventory verification fails.
        try:
            try:
                verify_idle()
                if list(self.modal.Sandbox.list()):
                    raise ValueError('active or ambiguous Sandbox at reconciliation')
            finally:
                current=self.check_credit()
                print('FINAL_AUTHENTICATED_METER_OBSERVED_USD='+current['gross']+
                      ' BILLED_USD=0 ATTEMPT_OBSERVED_DELTA_USD='+str(credit_number(current['gross'])-self.initial),flush=True)
        except BaseException:
            print('FINAL_RECONCILIATION_UNVERIFIED_OR_REJECTED; NO_RETRY_OR_RECOVERY',flush=True)
            raise
        print('FINAL_BILLING_AND_IDLE_OBSERVATION_PASS; NOT_SETTLED_INVOICE',flush=True)

    def retained_read(self,key,cap):
        remaining(self.deadline)
        self.control_budget.charge(cap)
        raw=read_bounded(self.volume,key,cap)
        remaining(self.deadline)
        return raw

    def write_control(self,key,raw,cap):
        if key not in (control(GEN)+'attempt.json',control(GEN)+'result.json'):
            raise ValueError('unreviewed control write')
        self.control_budget.charge(2*cap+4096)
        remaining(self.deadline)
        put_once(self.volume,key,raw,cap)
        remaining(self.deadline)

    def claim(self):
        if self.state!='reviewed':
            raise ValueError('compact authorization already consumed')
        self.state='failed'
        # Invalid authority must fail without even reconciliation provider calls.
        self.verify_activation(fresh=True)
        try:
            admit(self.plan,self.evidence,self.deadline,fresh=True)
            self.check_spending(prospective=True)
            verify_idle()
            pins(self.retained_read(MANIFEST,CAP))
            old=json.loads(self.retained_read('andarium-snapshot/snapshot_verified.json',4096))
            if old.get('image_id')!=SNAPSHOT or old.get('manifest_projects_verified_before_snapshot')!=1239:
                raise ValueError('original snapshot receipt differs')
            verify_receipts(lambda key,cap:self.retained_read(ROOT+key,cap))
            if hashlib.sha256(self.retained_read(ROOT_PREFIX+'manifest.json',1024**2)).hexdigest()!=ROOT_SEAL:
                raise ValueError('retained root receipt differs')
            verify_prior_attempts(self.retained_read,
                lambda vm:self.modal.Sandbox.from_id(vm).poll())
            verify_five_failed_attempts(self.modal,self.volume,self.retained_read)
            absent(self.volume,control(GEN));absent(self.volume,prefix(GEN))
            raw=attempt_receipt(self.source,GEN,8*GIB,self.plan,self.duration,self.estimate,credit_budget=self.credit_budget)
            self.check_spending(prospective=True)
            verify_idle()
            admit(self.plan,self.evidence,self.deadline,fresh=True)
            self.verify_activation(fresh=True)
            from modal_compact_launcher import validate_time
            validate_time(self)
            self.write_control(control(GEN)+'attempt.json',raw,4096)
            self.check_spending(prospective=True)
            verify_idle()
        except BaseException:
            self.reconcile()
            raise
        self.state='claimed'
        return raw

    def bind_existing_writer(self,writer_id):
        if self.state!='claimed':
            raise ValueError('compact writer not admitted or already bound')
        self.state='failed'
        if not isinstance(writer_id,str) or not re.fullmatch(r'sb-[A-Za-z0-9]+',writer_id):
            raise ValueError('exact provider writer identity required')
        self.verify_activation(fresh=False)
        try:
            self.check_spending()
            handle=self.modal.Sandbox.from_id(writer_id)
            active=list(self.modal.Sandbox.list())
            if handle.object_id!=writer_id or handle.poll() is not None or [h.object_id for h in active]!=[writer_id]:
                raise ValueError('single active writer identity not authenticated')
        except BaseException:
            self.reconcile()
            raise
        self.writer_id=writer_id
        self.state='bound'

    def terminated(self):
        if self.writer_id is None:return False
        handle=self.modal.Sandbox.from_id(self.writer_id)
        status=handle.poll()
        if handle.object_id!=self.writer_id or type(status) is not int:
            return False
        verify_idle()
        return not list(self.modal.Sandbox.list())

    def finish(self,local_result):
        if self.state!='bound':
            raise ValueError('compact writer not bound or already completed')
        self.state='failed'
        self.verify_activation(fresh=False)
        checked=False
        def reconcile_once():
            nonlocal checked
            checked=True
            self.reconcile()
        try:
            pins_out=self._finish(local_result,reconcile_once)
        finally:
            if not checked:
                reconcile_once()
        self.state='complete'
        return pins_out

    def _finish(self,local_result,reconcile_once):
        if not isinstance(local_result,dict) or set(local_result)!={'identity','manifest_sha256','encoded_bytes'}:
            raise ValueError('invalid compact guest result')
        # A fresh SDK handle is independent of guest mount cache; not proof
        # of durable provider storage until full independent readback.
        reader_volume=self.modal.Volume.from_name(VOLUME,environment_name='main',create_if_missing=False)
        reader_volume.hydrate()
        if reader_volume.object_id!=self.volume_id:
            raise ValueError('independent reader Volume identity differs')
        reader=ProviderReader(reader_volume,GEN,self.plan,self.deadline,budget=self.control_budget)
        def write(key,raw,cap):
            if key!=control(GEN)+'result.json':
                raise ValueError('unreviewed result path')
            self.write_control(key,raw,cap)
        pins_out=complete(source=self.source,generation=GEN,ident=local_result['identity'],
            seal=local_result['manifest_sha256'],logical=8*GIB,encoded_count=local_result['encoded_bytes'],
            plan=self.plan,evidence=self.evidence,duration=self.duration,estimate=self.estimate,
            deadline=self.deadline,store=reader,read_control=reader.read_control,write_control=write,
            terminated=self.terminated,check_spending=self.check_spending,reconcile=reconcile_once,
            credit_budget=self.credit_budget)
        return pins_out


def execute_bound(tx,budget):
    """One reviewed guest command and termination before compact completion.

    No allocation here. The mandatory runtime lock remains in force. Future
    controller must prove the bound writer's provider configuration and use
    the external hard deadline. No binary export or second VM.
    """
    if type(tx) is not CompactTransaction or tx.state!='bound':
        raise ValueError('exact single bound compact writer required')
    tx.verify_activation(fresh=False)
    from modal_compact_execution import source_bundle,stage_and_execute
    from modal_compact_runtime import PhaseBudget
    if type(budget) is not PhaseBudget:
        raise ValueError('exact compact phase reservation required')
    tx.state='executing'
    sb=None
    try:
        tx.check_spending()
        budget.cutoff(tx.deadline)
        candidate=tx.modal.Sandbox.from_id(tx.writer_id)
        if candidate.object_id!=tx.writer_id:
            raise ValueError('provider returned different writer identity')
        # Never retain an unrelated handle for failure cleanup.
        sb=candidate
        if sb.poll() is not None or [x.object_id for x in tx.modal.Sandbox.list()]!=[tx.writer_id]:
            raise ValueError('exact active compact writer required')
        # Confirm all staged source bytes are from the exact reviewed
        # authorization commit. No local untracked replacements.
        files=source_bundle(tx.source_root/'tools')
        for name,raw in files.items():
            remaining(tx.deadline)
            pinned=subprocess.check_output(['git','-C',str(tx.source_root),'show',
                                            tx.source+':tools/'+name],timeout=15)
            if raw!=pinned:
                raise ValueError('reviewed source changed: '+name)
        # Original preflight requires the independently pinned snapshot
        # mounted at BASE; a bound writer identity alone does not mount it.
        from modal_prepare_guest import BASE
        remaining(tx.deadline)
        snapshot=tx.modal.Image.from_id(SNAPSHOT)
        if snapshot.object_id!=SNAPSHOT:
            raise ValueError('pinned source snapshot identity differs')
        sb.mount_image(str(BASE),snapshot)
        remaining(tx.deadline)
        result=stage_and_execute(sb,files,source=tx.source,plan=tx.plan,batched=True,
            evidence=tx.evidence,duration=tx.duration,estimate=tx.estimate,
            budget=budget,deadline=tx.deadline,writer_deadline=tx.writer_deadline,
            writer_expires_utc=tx.writer_expires_utc,credit_budget=tx.credit_budget)
        remaining(tx.deadline)
    except BaseException:
        tx.state='failed'
        try:
            if sb is not None:
                if sb.object_id!=tx.writer_id:
                    raise ValueError('writer identity changed before failure cleanup')
                if sb.poll() is None:
                    sb.terminate(wait=True)
        finally:
            tx.reconcile()
        raise
    try:
        if sb.object_id!=tx.writer_id:
            raise ValueError('writer identity changed before termination')
        if sb.poll() is None:
            sb.terminate(wait=True)
        if tx.terminated() is not True:
            raise ValueError('compact writer termination unverified')
        remaining(tx.deadline)
    except BaseException:
        tx.state='failed'
        tx.reconcile()
        raise
    tx.state='bound'
    return tx.finish(result)
