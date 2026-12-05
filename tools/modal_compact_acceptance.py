"""Read-only compact preparation acceptance and authenticated recovery evidence.

Final owner dashboard observation is an attestation, not a provider byte API.
No allocation, upload, deletion, automatic restore or compilation here.
"""
from datetime import datetime,timedelta,timezone
from decimal import Decimal,InvalidOperation
import hashlib
import json
import os
from pathlib import Path
import re

from modal_authenticated_recovery import (REPO,BRANCH,ROOT,LOG_CAP,META_CAP,
    github_read,remaining)
from modal_compact_provider import GEN,APPROVAL,REVIEWED_VOLUME_ID
from modal_compact_completion import (EGRESS_METRIC,check_sixth_dashboard,window_dashboard,
    SIXTH_MONTHLY_CEILING,SIXTH_COMBINED_RESERVE,SIXTH_GROSS_FLOOR,
    utc,control)
from modal_compact_topology import CompactCapacity,STORAGE_CEILING,EGRESS_CEILING
from modal_compact_credit_budget import (validate_proof as validate_credit_proof, recheck as recheck_credit,
    MIN_PROVIDER_SECONDS, MAX_PROVIDER_SECONDS)
from modal_checkpoint_transport import SHA,prefix
from modal_dependency_ingress import encode
from modal_changed_layer import GIB,MIB
from modal_isolated_prepare import verify_recovery_receipts

PREPARATION='.github/workflows/andarium-compact-preparation-once.yml'
ACCEPTANCE='.github/workflows/andarium-compact-acceptance.yml'
ATTESTATION='docs/modal-compact-sixth-final-dashboard.json'
COMPACT_CAP=224*MIB
PINS_KEYS={'source','generation','attempt_sha256','result_sha256'}
SCOPE_KEYS={'source','generation','volume_id','writer_id','capacity','window',
            'initial_meter_usd','compute_reserve_usd','completed_utc','credit_budget',
            'provider_timeout_seconds','writer_started_utc','writer_expires_utc'}


def exact_sha(s):
    return isinstance(s,str) and re.fullmatch(r'[0-9a-f]{40}',s) is not None


def number(s):
    try:n=Decimal(s)
    except (InvalidOperation,TypeError,ValueError):raise ValueError('invalid authenticated meter') from None
    if not isinstance(s,str) or not n.is_finite() or n<0:
        raise ValueError('invalid authenticated meter')
    return n


def exact_pins(p,source):
    if not isinstance(p,dict) or set(p)!=PINS_KEYS or p['source']!=source or p['generation']!=GEN or any(not isinstance(p[k],str) or not SHA.fullmatch(p[k]) for k in ('attempt_sha256','result_sha256')):
        raise ValueError('compact completion pins differ')
    return p


def timestamp(s):
    if not isinstance(s,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?Z',s):
        raise ValueError('invalid Actions timestamp')
    return datetime.fromisoformat(s[:-1]+'+00:00')


class RunEvidence:
    def __init__(self,run_id,source,workflow,names,deadline,fetch,*,branch=BRANCH):
        if type(run_id) is not int or run_id<=0 or not exact_sha(source):
            raise ValueError('exact reviewed Actions source and run required')
        if branch not in (BRANCH,'review/modal-free-credit-feasibility-20261204','review/modal-runtime-scale-20261204','review/modal-promotion-queue-20261204','review/modal-sixth-rejected-submission-20261204','review/modal-sixth-evidence-integration-36f949ff-20261205'):
            raise ValueError('unreviewed evidence branch')
        self.run_id=run_id;self.source=source;self.workflow=workflow;self.branch=branch
        self.deadline=deadline;self.fetch=fetch
        self.meta()
        rows=json.loads(self.get('runs/'+str(run_id)+'/jobs?filter=all&per_page=100',META_CAP))
        jobs=rows.get('jobs')
        if rows.get('total_count')!=len(names) or not isinstance(jobs,list) or len(jobs)!=len(names):
            raise ValueError('unexpected Actions job inventory')
        self.jobs={}
        ids=set()
        for j in jobs:
            name=j.get('name');jid=j.get('id')
            if name not in names or name in self.jobs or type(jid) is not int or jid<=0 or jid in ids or j.get('run_id')!=run_id or j.get('head_sha')!=source or j.get('run_attempt')!=1 or j.get('status')!='completed' or j.get('conclusion')!='success':
                raise ValueError('unexpected authenticated job')
            ids.add(jid);self.jobs[name]=j

    def get(self,path,cap):
        remaining(self.deadline)
        raw=self.fetch(ROOT+path,cap,self.deadline)
        remaining(self.deadline)
        if not isinstance(raw,bytes) or not 0<len(raw)<=cap:
            raise ValueError('Actions evidence outside bound')
        return raw

    def meta(self):
        v=json.loads(self.get('runs/'+str(self.run_id),META_CAP))
        expected={'id':self.run_id,'head_sha':self.source,'path':self.workflow,
                  'head_branch':self.branch,'event':'push','run_attempt':1,
                  'status':'completed','conclusion':'success'}
        if any(v.get(k)!=val for k,val in expected.items()) or v.get('repository',{}).get('full_name')!=REPO or v.get('head_repository',{}).get('full_name')!=REPO:
            raise ValueError('not exact successful first-push workflow')
        return v

    def markers(self,job_name,step_name,prefixes,max_seconds):
        j=self.jobs[job_name]
        steps=[s for s in j.get('steps',[]) if s.get('name')==step_name]
        if len(steps)!=1 or steps[0].get('conclusion')!='success' or steps[0].get('status')!='completed':
            raise ValueError('actual execution step not successful')
        start=timestamp(steps[0]['started_at']);end=timestamp(steps[0]['completed_at'])+timedelta(seconds=1)
        if not 0<(end-start).total_seconds()<=max_seconds:
            raise ValueError('execution step outside bound')
        found=[];times=[]
        for line in self.get('jobs/'+str(j['id'])+'/logs',LOG_CAP).decode('utf-8').splitlines():
            stamp,sep,body=line.partition(' ')
            if not sep or not any(body.startswith(p) for p in prefixes):continue
            t=timestamp(stamp)
            if not start<=t<end:raise ValueError('receipt outside actual execution step')
            found.append(body);times.append(t)
        if tuple(x.split('=',1)[0] for x in found)!=prefixes or times!=sorted(times) or len(set(times))!=len(times):
            raise ValueError('missing, duplicate or unordered execution receipt')
        return found,times


def preparation(run_id,source,ident,seal,size,read,deadline,*,fetch=github_read):
    if size!=8*GIB:raise ValueError('only original full logical preparation is eligible')
    run=RunEvidence(run_id,source,PREPARATION,{'route','prepare'},deadline,fetch)
    route,rt=run.markers('route','Classify exact compact authorization push',('COMPACT_PUSH_ROUTE',),181)
    if route!=['COMPACT_PUSH_ROUTE=prepare']:raise ValueError('not actual preparation route')
    rows,times=run.markers('prepare','Single compact preparation and bounded independent persistence',
        ('COMPACT_PREPARATION_WRITER_ID','COMPACT_PREPARATION_SCOPE','COMPACT_PREPARATION_FORENSIC_PINS','FINAL_DASHBOARD_CAPACITY_ACCEPTANCE_REQUIRED; NO_RECOVERY_ACTIVATION'),1832)
    if rt[-1]>=times[0]:raise ValueError('preparation chronology differs')
    sid=rows[0].split('=',1)[1]
    scope=json.loads(rows[1].split('=',1)[1])
    pins=exact_pins(json.loads(rows[2].split('=',1)[1]),source)
    if not isinstance(scope,dict) or set(scope)!=SCOPE_KEYS or scope['source']!=source or scope['generation']!=GEN or scope['volume_id']!=REVIEWED_VOLUME_ID or scope['writer_id']!=sid or not re.fullmatch(r'sb-[A-Za-z0-9]+',sid):
        raise ValueError('compact preparation scope differs')
    plan=CompactCapacity(**scope['capacity']).validate()
    completed=utc(scope['completed_utc'])
    if plan.encoded_cap>COMPACT_CAP or not times[0]<=completed<=times[1]+timedelta(seconds=1):
        raise ValueError('compact completion capacity or clock differs')
    dash,expires=window_dashboard(scope['window'],completed)
    check_sixth_dashboard(dash)
    if plan.storage_used!=dash['storage_upper_bytes'] or plan.egress_used!=dash['egress_upper_bytes'] or times[0]<utc(scope['window']['admitted_utc']) or completed>=expires:
        raise ValueError('compact admitted window differs')
    initial=number(scope['initial_meter_usd']);reserve=number(scope['compute_reserve_usd'])
    proof=scope['credit_budget']
    seconds=scope['provider_timeout_seconds'];writer_expires=utc(scope['writer_expires_utc'])
    writer_started=utc(scope['writer_started_utc'])
    if (validate_credit_proof(proof,scope['window']['sha256'])!=reserve or
        number(proof['initial']['gross'])!=initial or type(seconds) is not int or
        not MIN_PROVIDER_SECONDS<=seconds<=MAX_PROVIDER_SECONDS or
        writer_expires>expires-timedelta(seconds=180) or
        not utc(scope['window']['admitted_utc'])<=writer_started<=times[0]<writer_expires or
        (writer_expires-writer_started).total_seconds()!=seconds):
        raise ValueError('invalid admitted credit or provider clock')
    evidence={'source':source,'attempt_sha256':pins['attempt_sha256'],'result_sha256':pins['result_sha256']}
    for key,cap in (('attempt',4096),('result',8192)):
        remaining(deadline)
        evidence[key]=read(control(GEN)+key+'.json',cap)
        remaining(deadline)
    verify_recovery_receipts(GEN,ident,seal,size,evidence,compact_cap=plan.encoded_cap)
    attempt=json.loads(evidence['attempt'])
    if (number(attempt['compute_ceiling_usd'])!=reserve or attempt.get('credit_budget')!=proof or
        attempt['timeout']!=(expires-utc(scope['window']['admitted_utc'])).total_seconds()):
        raise ValueError('attempt reserve differs from scope')
    run.meta()
    return evidence,scope,plan,times[-1]


def final_dashboard(doc,scope,plan,pins,run_id,finished,now):
    """Conservative owner-attested current workspace totals, no byte API claim."""
    if not isinstance(doc,dict) or set(doc)!={'schema','preparation_run_id','pins','volume_id','egress_metric',
            'dashboard','outstanding_storage','outstanding_egress','exclusive_workspace'}:
        raise ValueError('exact final dashboard attestation required')
    if type(doc['schema']) is not int or doc['schema']!=1 or type(doc['preparation_run_id']) is not int or doc['preparation_run_id']!=run_id or doc['pins']!=pins or doc['volume_id']!=REVIEWED_VOLUME_ID or doc['egress_metric']!=EGRESS_METRIC or doc['exclusive_workspace'] is not True:
        raise ValueError('dashboard acceptance identity differs')
    dash=doc['dashboard']
    observed=check_sixth_dashboard(dash)
    if not finished<=observed<=now<=observed+timedelta(minutes=15):
        raise ValueError('final dashboard must be fresh and post-preparation')
    # Observations are upper bounds; prevent optimistic accounting with
    # decreasing rounded totals or outstanding bytes. Keep remaining margin
    # and whole application transfer reserve even at final acceptance.
    for k in ('outstanding_storage','outstanding_egress'):
        if type(doc[k]) is not int or doc[k]<getattr(plan,k):
            raise ValueError('outstanding reserve may not decrease')
    if dash['storage_upper_bytes']<plan.storage_used or dash['egress_upper_bytes']<plan.egress_used:
        raise ValueError('workspace totals decreased; independent explanation required')
    if (dash['storage_upper_bytes']+doc['outstanding_storage']+plan.storage_reserve>=STORAGE_CEILING or
        dash['egress_upper_bytes']+doc['outstanding_egress']+plan.transfer_reserve>=EGRESS_CEILING):
        raise ValueError('final dashboard exceeds conservative absolute capacity')
    return hashlib.sha256(encode(doc)).hexdigest()


def acceptance_pins(run_id,source,evidence,scope,plan,finished,doc,now):
    p={k:evidence[k] for k in ('source','attempt_sha256','result_sha256')}|{'generation':GEN}
    seal=final_dashboard(doc,scope,plan,p,run_id,finished,now)
    return {'preparation_run_id':run_id,'preparation_pins':p,'acceptance_source':source,
            'dashboard_sha256':seal,'volume_id':REVIEWED_VOLUME_ID}


def authenticate_compact(run_id,source,generation,ident,seal,size,read,deadline,*,acceptance_run,acceptance_source,compact_cap,fetch=github_read):
    """Recovery inputs only after separate successful dashboard acceptance."""
    if generation!=GEN or type(acceptance_run) is not int or acceptance_run<=0 or not exact_sha(acceptance_source) or acceptance_source==source or acceptance_run==run_id:
        raise ValueError('distinct production compact acceptance required')
    evidence,scope,plan,finished=preparation(run_id,source,ident,seal,size,read,deadline,fetch=fetch)
    if compact_cap!=plan.encoded_cap:raise ValueError('recovery encoded cap differs')
    run=RunEvidence(acceptance_run,acceptance_source,ACCEPTANCE,{'accept'},deadline,fetch)
    rows,times=run.markers('accept','Authenticate completed compact checkpoint and final workspace observation',('COMPACT_DASHBOARD_ACCEPTANCE_PINS',),181)
    if times[0]<=finished:raise ValueError('acceptance predates completed preparation')
    got=json.loads(rows[0].split('=',1)[1])
    p={k:evidence[k] for k in ('source','attempt_sha256','result_sha256')}|{'generation':GEN}
    expected={'preparation_run_id':run_id,'preparation_pins':p,'acceptance_source':acceptance_source,'volume_id':REVIEWED_VOLUME_ID}
    if not isinstance(got,dict) or set(got)!=set(expected)|{'dashboard_sha256'} or any(got.get(k)!=v for k,v in expected.items()) or not isinstance(got['dashboard_sha256'],str) or not SHA.fullmatch(got['dashboard_sha256']):
        raise ValueError('authenticated final dashboard acceptance differs')
    run.meta()
    return evidence


def inspect_acceptance(root,env):
    """Future owner-attestation-only push, read-only provider inspection."""
    from modal_writable_push_route import push_delta,git
    from modal_compact_launcher import HISTORICAL,CONSUMED
    from modal_prepare_once import verify_idle
    from modal_vm_qualification import inspect_provider,VOLUME
    from modal_compact_provider import check_compact_reservation,compute_reserve,verify_consumed_source,verify_five_failed_attempts
    from modal_existing_input_evidence import read_bounded
    from time import monotonic
    import importlib.metadata
    root=Path(root).resolve(strict=True)
    sha,parent,changes=push_delta(root,env)
    verify_consumed_source(root,sha)
    path=root/ATTESTATION
    if changes!=('A\t'+ATTESTATION,) or path.is_symlink() or not path.is_file() or path.resolve(strict=True)!=path or not 0<path.stat().st_size<=4096 or git(root,'show',sha+':'+ATTESTATION)!=path.read_bytes():
        raise ValueError('sole final acceptance addition required')
    if git(root,'diff','--name-only',CONSUMED,sha,'--',*HISTORICAL):
        raise ValueError('consumed evidence changed')
    doc=json.loads(path.read_bytes())
    p=exact_pins(doc['pins'],parent)
    # Parent is the exact preparation authorization commit. No changed
    # implementation or carried-forward attestation may be accepted.
    from modal_sixth_rejected_submission import authorization_commit_path
    selected=authorization_commit_path(root,parent)
    approval=json.loads(git(root,'show',parent+':'+selected))
    if approval.get('generation')!=GEN or approval.get('volume_id')!=REVIEWED_VOLUME_ID or approval.get('max_seconds')!=MAX_PROVIDER_SECONDS or approval.get('max_credit_usd')!=2:
        raise ValueError('original preparation authorization differs')
    if importlib.metadata.version('modal')!='1.6.4':raise ValueError('reviewed SDK differs')
    import modal
    deadline=monotonic()+120
    w=modal.Workspace.from_context();w.hydrate()
    if w.name!='seanemcee':raise ValueError('workspace differs')
    inspect_provider(modal);verify_idle()
    vol=modal.Volume.from_name(VOLUME,environment_name='main',create_if_missing=False);vol.hydrate()
    if vol.object_id!=REVIEWED_VOLUME_ID:raise ValueError('Volume differs')
    verify_five_failed_attempts(modal,vol,lambda key,cap:read_bounded(vol,key,cap))
    # Read exactly the candidate's immutable result and manifest, no large
    # payload transfer. The original run proved full independent readback.
    raw=read_bounded(vol,control(GEN)+'result.json',8192)
    if hashlib.sha256(raw).hexdigest()!=p['result_sha256']:raise ValueError('retained result seal differs')
    result=json.loads(raw)
    ident=result['identity'];seal=result['manifest_sha256']
    evidence,scope,plan,finished=preparation(doc['preparation_run_id'],parent,ident,seal,8*GIB,
        lambda key,cap:read_bounded(vol,key,cap),deadline)
    if scope['capacity']!=approval['capacity'] or scope['window']['dashboard']!=approval['dashboard'] or evidence['result']!=raw:
        raise ValueError('original authorization or retained result differs')
    # With <=224 MiB and 16 MiB chunks the canonical manifest is small.
    manifest=read_bounded(vol,prefix(GEN)+'manifest.json',65536)
    if hashlib.sha256(manifest).hexdigest()!=seal:raise ValueError('retained manifest seal differs')
    handle=modal.Sandbox.from_id(scope['writer_id'])
    if handle.object_id!=scope['writer_id'] or type(handle.poll()) is not int:
        raise ValueError('writer termination not authenticated')
    reserve=number(scope['compute_reserve_usd'])
    recheck_credit(scope['credit_budget'],w.billing.summary(cycle='2026-12'),
        w.billing.rates(),scope['window']['sha256'])
    verify_idle()
    if list(modal.Sandbox.list()):raise ValueError('concurrent Sandbox')
    if [v.name for v in modal.Environment.objects.list()]!=['main'] or [v.name for v in modal.Volume.objects.list(environment_name='main')]!=[VOLUME]:
        raise ValueError('workspace scope drift')
    pins=acceptance_pins(doc['preparation_run_id'],sha,evidence,scope,plan,finished,doc,datetime.now(timezone.utc))
    remaining(deadline)
    print('COMPACT_DASHBOARD_ACCEPTANCE_PINS='+encode(pins).decode().strip(),flush=True)


if __name__=='__main__':
    inspect_acceptance(Path(__file__).resolve().parent.parent,os.environ)
