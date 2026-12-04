"""Distinct single-use preparation admission; no provider operations here."""
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import re
import subprocess

from modal_dependency_ingress import encode
from modal_existing_input_evidence import SNAPSHOT
from modal_qualification_admission import ROOT_IMAGE, check_event

GIB=1024**3
NEXT_KEY='20261204-preparation-qualified-once'
GEN='layer-'+NEXT_KEY
CONTROL='andarium-qualification/'+NEXT_KEY+'/'
APPROVAL='docs/modal-preparation-next-authorization.json'
PRIOR=(
    ('20261204-preparation-once','3e5134a380387770a96901096a14424602a385fb',
     'sb-01M8ZNNGTW1WK8Y5J4RFR9Q2PD'),
    ('20261204-preparation-corrected-once','c54fc66e5680c0184aae9420ba82828baadc8d7c',
     'sb-01M8ZPJYF18NKFVZWD5TCBZZCE'),
)
SHA=re.compile(r'[0-9a-f]{40}')


def load_authorization(root,env):
    """No old evidence, mixed-source commit, or rerun can authorize this attempt."""
    check_event(env)
    current=env.get('GITHUB_SHA','')
    if not SHA.fullmatch(current):
        raise ValueError('missing exact workflow commit')
    root=Path(root).resolve(strict=True)
    path=root/APPROVAL
    if path.is_symlink() or not path.is_file() or path.resolve(strict=True)!=path or not 0<path.stat().st_size<=4096:
        raise ValueError('new explicit single-use authorization missing')
    raw=path.read_bytes()
    doc=json.loads(raw)
    if not isinstance(doc,dict) or set(doc)!={'schema','generation','reviewed_source',
            'authorized_vm_count','max_seconds','max_credit_usd','out_of_pocket_limit_usd','dashboard'}:
        raise ValueError('invalid distinct preparation authorization')
    for k,v in {'schema':1,'authorized_vm_count':1,'max_seconds':1800,
                'max_credit_usd':3,'out_of_pocket_limit_usd':0}.items():
        if type(doc[k]) is not int or doc[k]!=v:
            raise ValueError('single preparation authorization differs: '+k)
    parent=doc['reviewed_source']
    if doc['generation']!=GEN or not isinstance(parent,str) or not SHA.fullmatch(parent):
        raise ValueError('authorization generation or reviewed revision mismatch')
    def git(*args):
        return subprocess.check_output(['git','-C',str(root),*args],timeout=15)
    if git('rev-parse','HEAD').decode().strip()!=current:
        raise ValueError('workflow checkout revision differs')
    if git('rev-list','--parents','-n','1',current).decode().split()!=[current,parent]:
        raise ValueError('authorization must directly follow the reviewed source')
    if git('diff-tree','--no-commit-id','--name-status','-r',current).decode().splitlines()!=['A\t'+APPROVAL]:
        raise ValueError('authorization commit must only add the new approval file')
    if git('show',current+':'+APPROVAL)!=raw or git('diff','--name-only','HEAD','--'):
        raise ValueError('authorization or tracked source differs from reviewed commit')
    evidence=doc['dashboard']
    if not isinstance(evidence,dict):
        raise ValueError('fresh reviewed dashboard evidence required')
    # Preserve the previous reviewed dashboard upper bounds; the separate
    # existing owner_gate checks the actual plan allowances and reserves.
    for k,cap in (('storage_upper_bytes',150*GIB),('egress_upper_bytes',GIB)):
        if type(evidence.get(k)) is not int or not 0<=evidence[k]<=cap:
            raise ValueError('reviewed dashboard upper bound exceeded: '+k)
    return evidence


def verify_prior_attempts(read_receipt,poll):
    """Require both historical immutable attempts and exact terminal statuses.

    Callbacks must read the existing retained receipts and authenticated
    Sandbox poll results. No receipt or termination can be synthesized.
    """
    for key,source,vm in PRIOR:
        raw=read_receipt('andarium-qualification/'+key+'/attempt.json',4096)
        if not isinstance(raw,bytes) or not 0<len(raw)<=4096:
            raise ValueError('missing bounded previous attempt receipt')
        row=json.loads(raw)
        if (not isinstance(row,dict) or encode(row)!=raw or
            set(row)!={'source','snapshot','root','timeout','max_credit_usd','layer_bytes',
                      'generation','compute_ceiling_usd'} or
            row['source']!=source or row['snapshot']!=SNAPSHOT or row['root']!=ROOT_IMAGE or
            row['generation']!='layer-'+key or type(row['layer_bytes']) is not int or
            row['layer_bytes']!=8*GIB or type(row['timeout']) is not int or
            not 900<=row['timeout']<=1800 or row['max_credit_usd']!='3'):
            raise ValueError('historical attempt identity differs: '+key)
        try:
            cost=Decimal(row['compute_ceiling_usd'])
        except (InvalidOperation,TypeError,ValueError):
            raise ValueError('historical compute ceiling invalid') from None
        if not isinstance(row['compute_ceiling_usd'],str) or not cost.is_finite() or not 0<cost<=Decimal('1.5'):
            raise ValueError('historical compute ceiling invalid')
        status=poll(vm)
        if type(status) is not int or status!=137:
            raise ValueError('previous termination identity differs: '+key)
    return True
