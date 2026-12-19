"""Bounded compact guest command protocol. No provider allocation.

The live runtime lock in modal_compact_provider remains mandatory. This
module supplies the exact source bundle and command for a future qualified
writer. Relative guest deadlines never extend the controller deadline.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from time import monotonic

from modal_changed_layer import remaining,GIB
from modal_compact_completion import attempt_receipt,control,utc,window_dashboard,check_sixth_dashboard
from modal_compact_credit_budget import (validate_proof as validate_credit_proof, MAX_PROVIDER_SECONDS,
    PUBLISH_SECONDS,COMMIT_SECONDS,INDEPENDENT_SECONDS)
from modal_compact_runtime import PhaseBudget,VOLUME_MOUNT
from modal_compact_topology import CompactCapacity
from modal_dependency_ingress import encode
from modal_isolated_prepare import KERNEL_SHA
from modal_checkpoint_transport import identity,SHA
from decimal import Decimal

from modal_compact_completion import SIXTH_GEN as GEN
TOOLS=Path('/andarium-tools')
ENTRY='modal_compact_entry.py'
SOURCE_CAP=4*1024**2
OUTPUT_CAP=8*1024**2
REQUEST_CAP=16384
REVIEWED_PHASES=PhaseBudget(PUBLISH_SECONDS,COMMIT_SECONDS,INDEPENDENT_SECONDS)
NAMES=(
    'modal_prepare_guest.py','modal_isolated_prepare.py','modal_changed_layer.py',
    'modal_checkpoint_transaction.py','modal_checkpoint_transport.py','modal_checkpoint_stage.py',
    'modal_clean_host_root.py','modal_dependency_ingress.py','modal_existing_input_evidence.py',
    'modal_retained_prepare.py','modal_offline_repo.py','modal_offline_producer.py',
    'modal_offline_kernel.py','modal_offline_host.sh','modal_auxiliary_pack.py',
    'modal_restored_base_verify.py','modal_vm_qualification.py','modal_qualification_budget.py',
    'modal_companion_sources.py','modal_auxiliary_materialize.py','modal_qualification_admission.py',
    'modal_compact_completion.py','modal_compact_runtime.py','modal_compact_topology.py',
    'modal_compact_layer.py','modal_compact_guest.py','modal_compact_execution.py',
    'modal_compact_credit_budget.py',ENTRY,
)

def source_bundle(root):
    root=Path(root).resolve(strict=True)
    files={}
    used=0
    for name in NAMES:
        p=root/name
        if p.is_symlink() or not p.is_file() or p.resolve(strict=True)!=p:
            raise ValueError('reviewed guest source unavailable: '+name)
        raw=p.read_bytes()
        used+=len(raw)
        if not raw or used>SOURCE_CAP:
            raise ValueError('guest source bundle cap exceeded')
        files[name]=raw
    return files

def seals(files):
    if set(files)!=set(NAMES) or any(not isinstance(x,bytes) or not x for x in files.values()) or sum(map(len,files.values()))>SOURCE_CAP:
        raise ValueError('incomplete reviewed source bundle')
    return {name:hashlib.sha256(raw).hexdigest() for name,raw in files.items()}

def request(source,plan,evidence,duration,estimate,budget,seconds,files,*,credit_budget,writer_expires_utc):
    if type(budget) is not PhaseBudget or budget!=REVIEWED_PHASES or type(seconds) is not int or not 0<seconds<=duration<=1800:
        raise ValueError('invalid remaining guest budget')
    budget.cutoff(monotonic()+seconds)
    check_sixth_dashboard(evidence['dashboard'])
    if validate_credit_proof(credit_budget,evidence['sha256'])!=estimate:
        raise ValueError('guest credit reserve differs')
    raw=attempt_receipt(source,GEN,8*GIB,plan,duration,estimate,credit_budget=credit_budget)
    data={'schema':1,'generation':GEN,'source':source,'duration':duration,
          'estimate':str(estimate),'seconds':seconds,'capacity':vars(plan),
          'dashboard':evidence,'phases':vars(budget),'attempt_sha256':hashlib.sha256(raw).hexdigest(),
          'sources':seals(files),'credit_budget':credit_budget,'writer_expires_utc':writer_expires_utc}
    result=encode(data)
    if len(result)>REQUEST_CAP:raise ValueError('guest request exceeds bound')
    return result

def checked_request(raw,expected,tools,volume):
    if not isinstance(raw,bytes) or not 0<len(raw)<=REQUEST_CAP or not isinstance(expected,str) or not SHA.fullmatch(expected) or hashlib.sha256(raw).hexdigest()!=expected:
        raise ValueError('guest request digest differs')
    doc=json.loads(raw)
    if (not isinstance(doc,dict) or encode(doc)!=raw or set(doc)!={'schema','generation','source','duration',
        'estimate','seconds','capacity','dashboard','phases','attempt_sha256','sources','credit_budget','writer_expires_utc'} or
        type(doc['schema']) is not int or doc['schema']!=1 or doc['generation']!=GEN):
        raise ValueError('invalid compact guest request')
    plan=CompactCapacity(**doc['capacity']).validate()
    budget=PhaseBudget(**doc['phases'])
    if budget!=REVIEWED_PHASES:
        raise ValueError('independent verification phase reservation differs')
    if type(doc['seconds']) is not int or type(doc['duration']) is not int or not 0<doc['seconds']<=doc['duration']<=1800:
        raise ValueError('invalid guest time bounds')
    deadline=monotonic()+doc['seconds']
    from datetime import datetime, timezone, timedelta
    now=datetime.now(timezone.utc)
    dashboard,expires=window_dashboard(doc['dashboard'],now)
    check_sixth_dashboard(dashboard)
    writer_expires=utc(doc['writer_expires_utc'])
    if not now<writer_expires<=min(expires-timedelta(seconds=budget.independent_seconds),
                                      now+timedelta(seconds=MAX_PROVIDER_SECONDS)):
        raise ValueError('writer deadline exceeds independently reserved window')
    # Neither transport time nor the independent readback budget renews the writer.
    deadline=min(deadline,monotonic()+int((expires-now).total_seconds()),
                 monotonic()+int((writer_expires-now).total_seconds())+budget.independent_seconds)
    budget.cutoff(deadline)
    from modal_compact_completion import admit
    admit(plan,doc['dashboard'],deadline)
    if seals(source_bundle(tools))!=doc['sources']:
        raise ValueError('staged guest source identities differ')
    validate_credit_proof(doc['credit_budget'],doc['dashboard']['sha256'])
    attempt=attempt_receipt(doc['source'],GEN,8*GIB,plan,doc['duration'],Decimal(doc['estimate']),credit_budget=doc['credit_budget'])
    if hashlib.sha256(attempt).hexdigest()!=doc['attempt_sha256']:
        raise ValueError('request attempt identity differs')
    p=Path(volume)/control(GEN)/'attempt.json'
    if p.resolve(strict=True)!=p or p.is_symlink() or not p.is_file() or p.stat().st_size!=len(attempt) or p.read_bytes()!=attempt:
        raise ValueError('mounted immutable attempt receipt differs')
    remaining(deadline)
    return plan,budget,deadline,doc

def result_from_output(output,plan,request_sha):
    if not isinstance(output,str) or len(output.encode())>OUTPUT_CAP:
        raise ValueError('guest output exceeds cap')
    marker='COMPACT_LOCAL_RESULT='
    rows=[line[len(marker):] for line in output.splitlines() if line.startswith(marker)]
    if len(rows)!=1:raise ValueError('missing or ambiguous compact result')
    obj=json.loads(rows[0])
    if not isinstance(obj,dict) or set(obj)!={'request_sha256','identity','manifest_sha256','encoded_bytes'} or obj['request_sha256']!=request_sha:
        raise ValueError('compact result request identity differs')
    identity(obj['identity'])
    if (obj['identity'].get('phase')!='source-prepared' or obj['identity']['kernel_sha256']!=KERNEL_SHA or
        not isinstance(obj['manifest_sha256'],str) or not SHA.fullmatch(obj['manifest_sha256']) or
        type(obj['encoded_bytes']) is not int or not 0<obj['encoded_bytes']<=plan.encoded_cap):
        raise ValueError('compact result bounds differ')
    return {k:obj[k] for k in ('identity','manifest_sha256','encoded_bytes')}

def stage_and_execute(sb,files,*,source,plan,evidence,duration,estimate,budget,deadline,writer_deadline,writer_expires_utc,credit_budget,batched=False):
    """Only called after authenticated single-writer binding and runtime gate.

    The V5 controller selects one batch. Historical callers retain per-file staging.
    The outer workflow timeout is still required for hung provider RPCs.
    """
    from modal_prepare_once import text_exec
    import tempfile
    seals(files)
    deadline=min(deadline,writer_deadline+budget.independent_seconds)
    command_end=min(writer_deadline,deadline-budget.independent_seconds)
    with tempfile.TemporaryDirectory(prefix='andarium-compact-source-') as td:
        root=Path(td)
        if batched:
            from andarium_v5_stage import stage
            stage(sb,files,root,command_end,text_exec)
        else:
            for name,raw in files.items():
                p=root/name;p.write_bytes(raw)
                remaining(command_end)
                sb.filesystem.copy_from_local(p,str(TOOLS/name))
                actual=text_exec(sb,['sha256sum',str(TOOLS/name)],command_end,256).split()
                if actual!=[hashlib.sha256(raw).hexdigest(),str(TOOLS/name)]:
                    raise ValueError('staged source hash differs: '+name)
        seconds=int(remaining(deadline))
        raw=request(source,plan,evidence,duration,estimate,budget,seconds,files,
                    credit_budget=credit_budget,writer_expires_utc=writer_expires_utc)
        digest=hashlib.sha256(raw).hexdigest()
        # Canonical request is an argument, not interpolated shell code.
        output=text_exec(sb,['python3','-B',str(TOOLS/ENTRY),raw.decode(),digest],command_end,OUTPUT_CAP)
        remaining(command_end)
        return result_from_output(output,plan,digest)
