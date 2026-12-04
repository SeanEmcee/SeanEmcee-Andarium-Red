"""Compact completion transaction for a separately authorized controller.

No launch entry point, provider credentials, allocations or automatic retry.
The existing raw launcher remains locked. Provider adapters must establish
actual single-writer scope, termination and authenticated account evidence.
"""
from decimal import Decimal
import hashlib
import json
import re
from time import monotonic

from modal_changed_layer import remaining
from modal_checkpoint_transport import prefix, SHA
from modal_dependency_ingress import encode, owner_gate
from modal_compact_layer import verify, validate, format_for_generation
from modal_compact_topology import CompactCapacity
from modal_isolated_prepare import verify_recovery_receipts, KERNEL_SHA
from modal_existing_input_evidence import SNAPSHOT
from modal_qualification_admission import ROOT_IMAGE

CONTROL_BYTES=4096+8192
FORMAT='ANDLAYER-C1'


def control(generation):
    prefix(generation)
    if not generation.startswith('layer-compact-'):
        raise ValueError('distinct compact generation required')
    return 'andarium-qualification/'+generation.removeprefix('layer-')+'/'


def admit(plan,evidence,deadline):
    if type(plan) is not CompactCapacity:
        raise ValueError('explicit compact capacity required')
    owner_gate(evidence,deadline)
    plan.validate()
    if (plan.storage_used!=evidence['storage_upper_bytes'] or
        plan.egress_used!=evidence['egress_upper_bytes']):
        raise ValueError('compact plan differs from fresh dashboard')
    remaining(deadline)


def attempt_receipt(source,generation,logical,plan,duration,estimate):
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
    return encode({'source':source,'snapshot':SNAPSHOT,'root':ROOT_IMAGE,
        'timeout':duration,'max_credit_usd':'3','layer_bytes':logical,
        'generation':generation,'compute_ceiling_usd':str(estimate),
        'format':format_for_generation(generation),'encoded_cap':plan.encoded_cap})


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
             terminated,check_spending,reconcile):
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
    attempt=attempt_receipt(source,generation,logical,plan,duration,estimate)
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
    remaining(deadline)
    return {'source':source,'generation':generation,
            'attempt_sha256':proof['attempt_sha256'],'result_sha256':proof['result_sha256']}
