"""Compact completion transaction for a separately authorized controller.

No launch entry point, provider credentials, allocations or automatic retry.
The existing raw launcher remains locked. Provider adapters must establish
actual single-writer scope, termination and authenticated account evidence.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
import re
from time import monotonic

from modal_changed_layer import remaining
from modal_checkpoint_transport import prefix, SHA
from modal_dependency_ingress import encode, owner_gate, TIB, TOTAL_CAP
from modal_compact_layer import verify, validate, format_for_generation
from modal_compact_topology import CompactCapacity
from modal_isolated_prepare import verify_recovery_receipts, KERNEL_SHA
from modal_existing_input_evidence import SNAPSHOT
from modal_qualification_admission import ROOT_IMAGE
from modal_compact_credit_budget import MAX_PROVIDER_SECONDS, MIN_CONTROLLER_SECONDS, validate_proof as validate_credit_proof

CONSUMED_GEN='layer-compact-dedup-20261204-preparation-once'
RETRY_GEN='layer-compact-dedup-20261204-preparation-retry-once'
THIRD_GEN='layer-compact-dedup-20261204-preparation-third-once'
FOURTH_GEN='layer-compact-dedup-20261204-preparation-fourth-once'
FIFTH_GEN='layer-compact-dedup-20261204-preparation-fifth-once'
SIXTH_GEN='layer-compact-dedup-20261204-preparation-sixth-once'
FAILED_COMPACT_GENERATIONS=(CONSUMED_GEN, RETRY_GEN, THIRD_GEN, FOURTH_GEN, FIFTH_GEN)
SIXTH_MONTHLY_CEILING=Decimal('42.50')
SIXTH_COMBINED_RESERVE=Decimal('28')
SIXTH_GROSS_FLOOR=Decimal('2.83932453')
CONTROL_BYTES=4096+8192
FORMAT='ANDLAYER-C1'


def control(generation):
    prefix(generation)
    if not generation.startswith('layer-compact-'):
        raise ValueError('distinct compact generation required')
    return 'andarium-qualification/'+generation.removeprefix('layer-')+'/'


# Explicit owner clarification: workspace-wide Modal dashboard task egress,
# not all physical SDK transport. Retain the conservative application reserve.
EGRESS_METRIC='modal-workspace-usage-billing-network-egress'
DASHBOARD_KEYS={'workspace','observed_utc','storage_upper_bytes','egress_upper_bytes',
                'storage_allowance_bytes','egress_allowance_bytes','included_compute_usd',
                'monthly_limit_usd','out_of_pocket_limit_usd'}
WINDOW_KEYS={'dashboard','admitted_utc','expires_utc','egress_metric','sha256'}


def utc(value):
    if not isinstance(value,str):
        raise ValueError('explicit UTC observation required')
    stamp=datetime.fromisoformat(value)
    if stamp.tzinfo is None or stamp.utcoffset()!=timedelta(0):
        raise ValueError('UTC observation required')
    return stamp


def check_dashboard(dashboard):
    # Same non-time bounds as original owner_gate, which remains unchanged.
    if not isinstance(dashboard,dict) or set(dashboard)!=DASHBOARD_KEYS or dashboard['workspace']!='seanemcee':
        raise ValueError('workspace dashboard evidence differs')
    for k in ('storage_upper_bytes','egress_upper_bytes','storage_allowance_bytes','egress_allowance_bytes'):
        if type(dashboard[k]) is not int or dashboard[k]<0:
            raise ValueError('invalid dashboard capacity')
    from modal_changed_layer import GIB
    if (dashboard['storage_allowance_bytes']!=TIB or dashboard['egress_allowance_bytes']!=TIB or
        dashboard['storage_upper_bytes']+TOTAL_CAP+GIB>TIB or dashboard['egress_upper_bytes']+TOTAL_CAP+GIB>TIB):
        raise ValueError('included capacity unavailable')
    # Historical sealed windows remain valid. A revised limit alone does
    # not prove eligible credit coverage. The sixth contract must also
    # invoke check_sixth_dashboard before accepting any provider action.
    credit,limit,spend=(dashboard[k] for k in ('included_compute_usd','monthly_limit_usd','out_of_pocket_limit_usd'))
    if type(spend) is not int or spend!=0:
        raise ValueError('dashboard spending differs')
    historical=type(credit) is int and type(limit) is int and credit==limit==30
    revised=(type(credit) in (int,float) and type(limit) is float and
             limit==float(SIXTH_MONTHLY_CEILING) and
             Decimal(str(credit)).is_finite() and Decimal(str(credit))>=SIXTH_MONTHLY_CEILING)
    if not (historical or revised):
        raise ValueError('dashboard spending differs')
    return utc(dashboard['observed_utc'])


def check_sixth_dashboard(dashboard):
    observed=check_dashboard(dashboard)
    if type(dashboard['monthly_limit_usd']) is not int or dashboard['monthly_limit_usd']!=30 or type(dashboard['included_compute_usd']) is not int or dashboard['included_compute_usd']!=30:
        raise ValueError('sixth attempt requires exact USD30 free-credit limit')
    return observed


def make_window(dashboard,now,expires):
    """Freeze the exact admitted dashboard and absolute execution deadline."""
    observed=check_dashboard(dashboard)
    if not observed<=now<=observed+timedelta(minutes=15) or not now<expires<=observed+timedelta(minutes=30):
        raise ValueError('dashboard observation or execution window invalid')
    # Canonical copy prevents aliasing the input dict. Digest is integrity,
    # not standalone authority: controller pins exact approval-only Git commit.
    body={'dashboard':json.loads(encode(dashboard)),'admitted_utc':now.isoformat(),
          'expires_utc':expires.isoformat(),'egress_metric':EGRESS_METRIC}
    return body|{'sha256':hashlib.sha256(encode(body)).hexdigest()}


def window_dashboard(evidence,now,*,fresh=False):
    if not isinstance(evidence,dict) or set(evidence)!=WINDOW_KEYS:
        raise ValueError('exact compact authorization window required')
    body={k:v for k,v in evidence.items() if k!='sha256'}
    if evidence['sha256']!=hashlib.sha256(encode(body)).hexdigest() or evidence['egress_metric']!=EGRESS_METRIC:
        raise ValueError('compact authorization window changed')
    dashboard=evidence['dashboard']
    observed=check_dashboard(dashboard)
    admitted=utc(evidence['admitted_utc'])
    expires=utc(evidence['expires_utc'])
    if not observed<=admitted<=observed+timedelta(minutes=15) or not admitted<=now<expires<=observed+timedelta(minutes=30):
        raise ValueError('compact authorization expired or inconsistent')
    if fresh and now>observed+timedelta(minutes=15):
        raise ValueError('dashboard expired before claim')
    return dashboard,expires


def admit(plan,evidence,deadline,*,fresh=False):
    if type(plan) is not CompactCapacity:
        raise ValueError('explicit compact capacity required')
    if isinstance(evidence,dict) and set(evidence)==DASHBOARD_KEYS:
        # Historical fixture/legacy caller remains on original strict gate.
        # The production controller always constructs an admitted window.
        owner_gate(evidence,deadline)
        dashboard=evidence
    else:
        now=datetime.now(timezone.utc)
        dashboard,expires=window_dashboard(evidence,now,fresh=fresh)
        if now+timedelta(seconds=remaining(deadline))>expires:
            raise ValueError('compact relative deadline extends authorization')
    plan.validate()
    if (plan.storage_used!=dashboard['storage_upper_bytes'] or
        plan.egress_used!=dashboard['egress_upper_bytes']):
        raise ValueError('compact plan differs from admitted dashboard')
    remaining(deadline)


def attempt_receipt(source,generation,logical,plan,duration,estimate,*,credit_budget=None):
    if not isinstance(source,str) or not re.fullmatch(r'[0-9a-f]{40}',source):
        raise ValueError('exact reviewed source required')
    control(generation)
    if type(plan) is not CompactCapacity:
        raise ValueError('explicit compact capacity required')
    plan.validate()
    from modal_changed_layer import size_ok
    size_ok(logical)
    if plan.encoded_cap>=logical or type(duration) is not int or not 900<=duration<=1800:
        raise ValueError('invalid compact attempt reservation')
    if type(estimate) is not Decimal or not estimate.is_finite() or not 0<estimate<=Decimal('1.5'):
        raise ValueError('invalid compact compute reserve')
    fields={'source':source,'snapshot':SNAPSHOT,'root':ROOT_IMAGE,
        'timeout':duration,'max_credit_usd':'3','layer_bytes':logical,
        'generation':generation,'compute_ceiling_usd':str(estimate),
        'format':format_for_generation(generation),'encoded_cap':plan.encoded_cap}
    if generation==SIXTH_GEN:
        if duration<MIN_CONTROLLER_SECONDS or validate_credit_proof(credit_budget)!=estimate:
            raise ValueError('sixth attempt credit or controller duration differs')
        fields.update(max_credit_usd='2',provider_timeout_cap_seconds=MAX_PROVIDER_SECONDS,
                      credit_budget=credit_budget)
    elif credit_budget is not None:
        raise ValueError('new credit receipt on historical generation')
    return encode(fields)


class BoundedReader:
    """Charge all external bytes, including partial/failed reads.

    The adapter must stream provider bytes, not prefetch an unbounded body.
    Client accounting is not a provider quota or proof of wire-byte totals.
    """
    def __init__(self,store,generation,cap,deadline):
        self.store=store
        self.root=prefix(generation)
        self.cap=cap
        self.used=0
        self.deadline=deadline

    def read(self,path):
        if not path.startswith(self.root):
            raise ValueError('external compact read scope')
        remaining(self.deadline)
        for block in self.store.read(path):
            remaining(self.deadline)
            if not isinstance(block,bytes) or len(block)>self.cap-self.used:
                raise ValueError('external compact read reservation exceeded')
            self.used+=len(block)
            yield block
        remaining(self.deadline)


def complete(*,source,generation,ident,seal,logical,encoded_count,plan,evidence,
             duration,estimate,deadline,store,read_control,write_control,
             terminated,check_spending,reconcile,credit_budget=None):
    """Independently verify a committed generation after the writer exits.

    store MUST be a separate provider reader (e.g. Volume.read_file), not
    the guest's mount. Callbacks are supplied by the reviewed controller;
    none is a substitute for independently authenticated provider evidence.
    No success pins until result readback and final reconciliation succeed.
    """
    admit(plan,evidence,deadline)
    validate(generation,ident,logical,plan.encoded_cap)
    if (ident['kernel_sha256']!=KERNEL_SHA or not isinstance(seal,str) or not SHA.fullmatch(seal)
        or type(encoded_count) is not int or not 0<encoded_count<=plan.encoded_cap):
        raise ValueError('invalid compact completion identity')
    root=control(generation)
    if generation==SIXTH_GEN:
        check_sixth_dashboard(evidence['dashboard'])
        validate_credit_proof(credit_budget,evidence['sha256'])
    attempt=attempt_receipt(source,generation,logical,plan,duration,estimate,credit_budget=credit_budget)
    result=encode({'generation':generation,'identity':ident,'manifest_sha256':seal,
        'verified_bytes':logical,'source_restore_verified':False,'format':format_for_generation(generation),
        'encoded_cap':plan.encoded_cap,'encoded_bytes':encoded_count})
    if len(attempt)>4096 or len(result)>8192:
        raise ValueError('compact control receipt exceeds bounds')
    def exact(key,expected,cap):
        remaining(deadline)
        raw=read_control(root+key,cap)
        remaining(deadline)
        if not isinstance(raw,bytes) or raw!=expected:
            raise ValueError('compact control readback differs: '+key)
        return raw
    try:
        if terminated() is not True:
            raise ValueError('compact writer termination not authenticated')
        check_spending()
        exact('attempt.json',attempt,4096)
        reader=BoundedReader(store,generation,plan.remote_bytes,deadline)
        count=verify(reader,generation,ident,seal,logical,plan.encoded_cap,deadline)
        if count!=encoded_count:
            raise ValueError('independent compact byte count differs')
        check_spending()
        remaining(deadline)
        # A result is forensic until final reconciliation and Actions success.
        write_control(root+'result.json',result,8192)
        exact('result.json',result,8192)
        exact('attempt.json',attempt,4096)
        proof={'source':source,'attempt':attempt,'result':result,
               'attempt_sha256':hashlib.sha256(attempt).hexdigest(),
               'result_sha256':hashlib.sha256(result).hexdigest()}
        verify_recovery_receipts(generation,ident,seal,logical,proof,
                                 compact_cap=plan.encoded_cap)
    finally:
        reconcile()
    remaining(deadline)
    if terminated() is not True:
        raise ValueError('compact writer termination changed')
    admit(plan,evidence,deadline)
    return {'source':source,'generation':generation,
            'attempt_sha256':proof['attempt_sha256'],'result_sha256':proof['result_sha256']}
