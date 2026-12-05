"""Read-only external authentication of original preparation completion.

Run outside the guest using an already authenticated GitHub CLI with Actions
read permission. No provider allocation, token forwarding, upload, or restore
activation. Raw candidate receipts are supplied by an independent bounded
reader; their trust anchors come only from the selected successful Actions job.
"""
import json
import re
import subprocess
from time import monotonic

from modal_checkpoint_transport import SHA, prefix
from modal_isolated_prepare import verify_recovery_receipts

REPO='SeanEmcee/SeanEmcee-Andarium-Red'
BRANCH='build/modal-android17-readiness'
WORKFLOW='.github/workflows/andarium-modal-preparation-once.yml'
ROOT='repos/'+REPO+'/actions/'
LOG_CAP=8*1024**2
META_CAP=1024**2
MARKER=re.compile(rb'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z RECOVERY_RECEIPT_PINS=(\{[^\r\n]+\})$')


def remaining(deadline):
    left=deadline-monotonic()
    if left<=0:
        raise TimeoutError('recovery evidence deadline reached')
    return left


def github_read(path,cap,deadline):
    # Only fixed repository Actions GET endpoints. gh owns authentication
    # and redirects; do not expose token values or forward them to the guest.
    if not re.fullmatch(r'repos/SeanEmcee/SeanEmcee-Andarium-Red/actions/(?:runs/[1-9][0-9]*(?:/jobs\?filter=all&per_page=100)?|jobs/[1-9][0-9]*/logs|workflows/(?:andarium-sixth-rejected-submission-review|andarium-sixth-evidence-integration-review)\.yml/runs\?event=push&head_sha=[0-9a-f]{40}&per_page=100)',path):
        raise ValueError('unreviewed GitHub evidence endpoint')
    command=['gh','api','--hostname','github.com','--method','GET']
    # Actions job logs contain ANSI sequences in unrelated setup lines.
    # Capture them privately as bytes, never forward them to a terminal.
    # Keep metadata requests strict and exact raw marker matching unchanged.
    if re.fullmatch(r'repos/SeanEmcee/SeanEmcee-Andarium-Red/actions/jobs/[1-9][0-9]*/logs',path):
        command.append('--allow-escape-sequences')
    p=subprocess.run(command+[path],
                     check=True,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                     timeout=min(30,remaining(deadline)))
    remaining(deadline)
    if not 0<len(p.stdout)<=cap:
        raise ValueError('GitHub evidence response outside byte bound')
    return p.stdout


def authenticate(run_id,source,generation,ident,seal,size,read_receipt,deadline,*,fetch=github_read,compact_cap=None,acceptance_run=None,acceptance_source=None):
    """Authenticate successful exact run/job and return existing restore gate input.

    The caller supplies the independently reviewed source SHA and run ID,
    and a bounded reader of the exact retained candidate receipts. This is
    not full payload readback or a substitute for fresh restore authorization.
    """
    from modal_compact_completion import FAILED_COMPACT_GENERATIONS, SIXTH_GEN
    if generation in FAILED_COMPACT_GENERATIONS:
        raise ValueError('consumed failed compact preparation is ineligible for recovery')
    if generation==SIXTH_GEN:
        from modal_compact_acceptance import authenticate_compact
        return authenticate_compact(run_id,source,generation,ident,seal,size,read_receipt,deadline,
            acceptance_run=acceptance_run,acceptance_source=acceptance_source,compact_cap=compact_cap,fetch=fetch)
    if isinstance(generation,str) and generation.startswith('layer-compact-'):
        raise ValueError('unreviewed compact recovery generation')
    if acceptance_run is not None or acceptance_source is not None:
        raise ValueError('compact acceptance is not legacy recovery authority')
    if type(run_id) is not int or run_id<=0 or not isinstance(source,str) or not re.fullmatch(r'[0-9a-f]{40}',source):
        raise ValueError('explicit reviewed workflow and source required')
    prefix(generation)
    if not generation.startswith('layer-') or generation in (
            'layer-20261204-preparation-once','layer-20261204-preparation-corrected-once'):
        raise ValueError('ineligible preparation generation')
    def get(path,cap):
        remaining(deadline)
        data=fetch(ROOT+path,cap,deadline)
        remaining(deadline)
        if not isinstance(data,bytes) or not 0<len(data)<=cap:
            raise ValueError('invalid bounded GitHub evidence')
        return data
    def run_meta():
        run=json.loads(get('runs/'+str(run_id),META_CAP))
        if (run.get('id')!=run_id or run.get('head_sha')!=source or
            run.get('path')!=WORKFLOW or run.get('head_branch')!=BRANCH or
            run.get('event')!='push' or run.get('run_attempt')!=1 or
            run.get('status')!='completed' or run.get('conclusion')!='success' or
            run.get('repository',{}).get('full_name')!=REPO or
            run.get('head_repository',{}).get('full_name')!=REPO):
            raise ValueError('not the successful reviewed preparation workflow')
        return run
    run_meta()
    jobs=json.loads(get('runs/'+str(run_id)+'/jobs?filter=all&per_page=100',META_CAP))
    if jobs.get('total_count')!=1 or not isinstance(jobs.get('jobs'),list) or len(jobs['jobs'])!=1:
        raise ValueError('ambiguous preparation job inventory')
    job=jobs['jobs'][0]
    job_id=job.get('id')
    if (type(job_id) is not int or job_id<=0 or job.get('name')!='prepare' or
        job.get('run_id')!=run_id or job.get('run_attempt')!=1 or job.get('head_sha')!=source or
        job.get('status')!='completed' or job.get('conclusion')!='success'):
        raise ValueError('not the successful original preparation job')
    steps=[s for s in job.get('steps',[]) if s.get('name')=='Single conditional preparation and bounded persistence']
    if len(steps)!=1 or steps[0].get('conclusion')!='success':
        raise ValueError('preparation execution step not successful')
    logs=get('jobs/'+str(job_id)+'/logs',LOG_CAP)
    rows=[m.group(1) for line in logs.splitlines() if (m:=MARKER.fullmatch(line))]
    if len(rows)!=1:
        raise ValueError('missing or ambiguous independent recovery receipt pins')
    pins=json.loads(rows[0])
    if (not isinstance(pins,dict) or set(pins)!={'source','generation','attempt_sha256','result_sha256'} or
        pins['source']!=source or pins['generation']!=generation or
        any(not isinstance(pins[k],str) or not SHA.fullmatch(pins[k]) for k in ('attempt_sha256','result_sha256'))):
        raise ValueError('workflow receipt pins differ')
    # Scope candidate reads to the same exact generation, no listing or writes.
    control='andarium-qualification/'+generation.removeprefix('layer-')+'/'
    evidence={'source':source,'attempt_sha256':pins['attempt_sha256'],'result_sha256':pins['result_sha256']}
    for key,cap in (('attempt',4096),('result',8192)):
        remaining(deadline)
        evidence[key]=read_receipt(control+key+'.json',cap)
        remaining(deadline)
    verify_recovery_receipts(generation,ident,seal,size,evidence,compact_cap=compact_cap)
    # A rerun or changed conclusion during retrieval is not an eligible receipt.
    run_meta()
    remaining(deadline)
    return evidence


# Historical prerequisite only; never an authorization for a writable mount.
READONLY_RUN=47419965136
READONLY_JOB=145345592768
READONLY_SOURCE='5e2a7854f4ab0ea9221ced060c6e6532dcbecdd8'
READONLY_WORKFLOW='.github/workflows/andarium-readonly-runtime-qualification.yml'
READONLY_STEP='One five-minute read-only VM after final authenticated admission'
READONLY_VM='sb-01M91C8GQTA1XFJ0Z7M16F9DZD'
# These exact lines were retrieved from the authenticated successful job.
# Do not accept the earlier credential-free fixture's success marker.
READONLY_MARKERS=(
    'READ_ONLY_PROBE_ADMISSION_PASS RESERVE_USD=0.22267200',
    'READ_ONLY_PROBE_SANDBOX_ID='+READONLY_VM,
    'ACTUAL_GUEST_SOURCE_BYTES_VERIFIED=262462',
    'READ_ONLY_PROBE_TERMINATION_VERIFIED',
    'READ_ONLY_PROBE_FINAL_METER_USD=1.93932453 OBSERVED_DELTA_USD=0E-8',
    'READ_ONLY_RUNTIME_QUALIFICATION_PASS; NO_PERSISTENT_VOLUME_WRITES; FULL_PREPARATION_LOCKED',
)
READONLY_PREFIXES=tuple(x.split('=',1)[0].split(' ',1)[0].split(';',1)[0] for x in READONLY_MARKERS)


def authenticate_readonly_runtime(deadline,*,fetch=github_read):
    """Authenticate the one actual read-only run; not current account evidence.

    Bind to exact historical workflow, source, job, first attempt and real
    execution step. The known controller validates the guest result before
    emitting its final pass. Never infer writable topology, persistent commit,
    metered wire-byte bounds, present capacity, or final invoice settlement.
    """
    from datetime import datetime,timedelta
    def get(path,cap):
        remaining(deadline)
        raw=fetch(ROOT+path,cap,deadline)
        remaining(deadline)
        if not isinstance(raw,bytes) or not 0<len(raw)<=cap:
            raise ValueError('read-only runtime evidence outside bound')
        return raw
    def run_meta():
        v=json.loads(get('runs/'+str(READONLY_RUN),META_CAP))
        expected={'id':READONLY_RUN,'head_sha':READONLY_SOURCE,'path':READONLY_WORKFLOW,
            'head_branch':BRANCH,'event':'push','run_attempt':1,
            'status':'completed','conclusion':'success'}
        if any(v.get(k)!=val for k,val in expected.items()) or v.get('repository',{}).get('full_name')!=REPO or v.get('head_repository',{}).get('full_name')!=REPO:
            raise ValueError('historical read-only runtime workflow differs')
    run_meta()
    rows=json.loads(get('runs/'+str(READONLY_RUN)+'/jobs?filter=all&per_page=100',META_CAP))
    if rows.get('total_count')!=1 or not isinstance(rows.get('jobs'),list) or len(rows['jobs'])!=1:
        raise ValueError('ambiguous read-only runtime job')
    job=rows['jobs'][0]
    expected={'id':READONLY_JOB,'run_id':READONLY_RUN,'head_sha':READONLY_SOURCE,
        'run_attempt':1,'name':'qualification','status':'completed','conclusion':'success'}
    if any(job.get(k)!=val for k,val in expected.items()):
        raise ValueError('historical read-only runtime job differs')
    steps=[step for step in job.get('steps',[]) if step.get('name')==READONLY_STEP]
    if len(steps)!=1 or steps[0].get('number')!=6 or steps[0].get('conclusion')!='success' or steps[0].get('status')!='completed':
        raise ValueError('actual provider execution step not successful')
    def timestamp(value):
        if not isinstance(value,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?Z',value):
            raise ValueError('invalid runtime evidence timestamp')
        return datetime.fromisoformat(value[:-1]+'+00:00')
    start=timestamp(steps[0]['started_at'])
    # Actions metadata has second precision; permit the final fractional second.
    end=timestamp(steps[0]['completed_at'])+timedelta(seconds=1)
    if not 0<(end-start).total_seconds()<=421:
        raise ValueError('actual runtime step duration outside bound')
    found=[]
    times=[]
    for line in get('jobs/'+str(READONLY_JOB)+'/logs',LOG_CAP).decode('utf-8').splitlines():
        stamp,sep,body=line.partition(' ')
        if not sep or not any(body.startswith(p) for p in READONLY_PREFIXES):
            continue
        t=timestamp(stamp)
        if start<=t<end:
            found.append(body)
            times.append(t)
    if tuple(found)!=READONLY_MARKERS or len(times)!=len(set(times)) or times!=sorted(times) or (times[3]-times[1]).total_seconds()>300:
        raise ValueError('actual read-only runtime markers missing, changed or ambiguous')
    run_meta()
    remaining(deadline)
    return {'run_id':READONLY_RUN,'job_id':READONLY_JOB,'source':READONLY_SOURCE,
        'sandbox_id':READONLY_VM,'readonly_mount':True,'donor_views':5,
        'snapshot_sample':True,'manifest_projects':1239,'private_namespace':True,
        'terminated':True,'writable_checkpoint':False,'wire_quota_verified':False}


# Historical synthetic writable qualification, not Android preparation.
WRITABLE_RUN=47424802047
WRITABLE_SOURCE='97408b572b179e6be3efaa1b28ee823674b46746'
WRITABLE_WORKFLOW='.github/workflows/andarium-writable-runtime-retry.yml'
WRITABLE_ROUTE_JOB=145362387934
WRITABLE_JOB=145362463236
WRITABLE_SKIPPED_JOB=145362465940
WRITABLE_VM='sb-01M91DY405K417X8QSTAY4MAWY'
WRITABLE_MARKERS=(
    "WRITABLE_QUALIFICATION_ADMISSION_PASS RESERVE_USD=0.22267200 PERSISTENT_RESERVE_BYTES=12595200 TRANSFER_RESERVE_BYTES=83935232",
    "WRITABLE_QUALIFICATION_SANDBOX_ID=sb-01M91DY405K417X8QSTAY4MAWY",
    "WRITABLE_QUALIFICATION_SOURCE_BYTES=315318",
    "WRITABLE_MOUNT_DIAGNOSTIC={\"descriptor_id\":34,\"descriptor_readonly\":false,\"path_readonly\":false,\"rows\":[{\"id\":33,\"mount\":{\"ro\":1,\"rw\":0},\"super\":{\"ro\":1,\"rw\":0}},{\"id\":34,\"mount\":{\"ro\":0,\"rw\":1},\"super\":{\"ro\":0,\"rw\":1}}],\"stage\":\"before_generation\"}",
    "WRITABLE_MOUNT_DIAGNOSTIC={\"descriptor_id\":34,\"descriptor_readonly\":false,\"path_readonly\":false,\"rows\":[{\"id\":33,\"mount\":{\"ro\":1,\"rw\":0},\"super\":{\"ro\":1,\"rw\":0}},{\"id\":34,\"mount\":{\"ro\":0,\"rw\":1},\"super\":{\"ro\":0,\"rw\":1}}],\"stage\":\"before_setup\"}",
    "WRITABLE_MOUNT_DIAGNOSTIC={\"descriptor_id\":34,\"descriptor_readonly\":false,\"path_readonly\":false,\"rows\":[{\"id\":33,\"mount\":{\"ro\":1,\"rw\":0},\"super\":{\"ro\":1,\"rw\":0}},{\"id\":34,\"mount\":{\"ro\":0,\"rw\":1},\"super\":{\"ro\":0,\"rw\":1}}],\"stage\":\"after_commit\"}",
    "WRITABLE_QUALIFICATION_LOCAL_RESULT={\"donor_views\":5,\"encoded_bytes\":2110891,\"generation\":\"layer-compact-dedup-qualification-20261204-routing-fixed-once\",\"identity\":{\"build_number\":\"1001\",\"kernarium\":\"fbe12ee72d195f0241c4fc24090a98b259026604\",\"kernel_sha256\":\"3517c0e56f361e1993fd9da91dda03be30853054f665834d50a8c15531d188ea\",\"out_path\":\"/work/aosp17/out/andarium-red-userdebug\",\"phase\":\"source-prepared\",\"prepared_source_sha256\":\"afbd8d7d0f9288432fd59f8d7c46f3c19c71e81daa407b02a90aa6e5fabf25cb\",\"red\":\"9c8ef6179fc2eac39b206f6afdd2beff350aa999\",\"snapshot\":\"im-01M83T5HTZS15J4ARK4DE1JYMA\",\"source_path\":\"/work/aosp17\",\"toolchain_sha256\":\"d71de722215875fa593e897143f8f9b164be07dc72a4bb4823bf17f42c2dfe73\",\"variant\":\"userdebug\"},\"manifest_sha256\":\"efe42332e35dd8db87ebb6861b383afc69a36aacaeea916de91b1424eef49dba\"}",
    "WRITABLE_QUALIFICATION_TERMINATED=sb-01M91DY405K417X8QSTAY4MAWY",
    "WRITABLE_QUALIFICATION_INDEPENDENT_FULL_READBACK_BYTES=67108864 ENCODED_BYTES=2110891",
    "WRITABLE_QUALIFICATION_FINAL_METER_USD=1.94932453 OBSERVED_DELTA_USD=0E-8",
    "WRITABLE_RUNTIME_QUALIFICATION_PASS; SYNTHETIC_ONLY; FULL_PREPARATION_LOCKED",
)
WRITABLE_PREFIXES=tuple(dict.fromkeys(x.split('=',1)[0].split(' ',1)[0].split(';',1)[0] for x in WRITABLE_MARKERS))


def authenticate_writable_runtime(deadline,*,fetch=github_read):
    """Authenticate exact successful route, execution and independent recovery.

    The synthetic image is not an Android checkpoint. No provider calls,
    fresh account capacity, new authorization or wire-byte quota implied.
    """
    from datetime import datetime,timedelta
    def get(path,cap):
        remaining(deadline)
        raw=fetch(ROOT+path,cap,deadline)
        remaining(deadline)
        if not isinstance(raw,bytes) or not 0<len(raw)<=cap:
            raise ValueError('writable evidence outside byte bound')
        return raw
    def meta():
        v=json.loads(get('runs/'+str(WRITABLE_RUN),META_CAP))
        expected={'id':WRITABLE_RUN,'head_sha':WRITABLE_SOURCE,'path':WRITABLE_WORKFLOW,
            'head_branch':BRANCH,'event':'push','run_attempt':1,'status':'completed','conclusion':'success'}
        if any(v.get(k)!=val for k,val in expected.items()) or v.get('repository',{}).get('full_name')!=REPO or v.get('head_repository',{}).get('full_name')!=REPO:
            raise ValueError('historical writable run differs')
    def timestamp(value):
        if not isinstance(value,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?Z',value):
            raise ValueError('invalid writable timestamp')
        return datetime.fromisoformat(value[:-1]+'+00:00')
    def markers(job,step_name,number,expected,prefixes,max_seconds):
        steps=[s for s in job.get('steps',[]) if s.get('name')==step_name]
        if len(steps)!=1 or steps[0].get('number')!=number or steps[0].get('status')!='completed' or steps[0].get('conclusion')!='success':
            raise ValueError('writable evidence step differs')
        start=timestamp(steps[0]['started_at'])
        end=timestamp(steps[0]['completed_at'])+timedelta(seconds=1)
        if not 0<(end-start).total_seconds()<=max_seconds:
            raise ValueError('writable evidence step outside deadline')
        found=[];times=[]
        for line in get('jobs/'+str(job['id'])+'/logs',LOG_CAP).decode('utf-8').splitlines():
            stamp,sep,body=line.partition(' ')
            if not sep or not any(body.startswith(p) for p in prefixes):continue
            t=timestamp(stamp)
            if not start<=t<end:
                raise ValueError('writable evidence outside actual step')
            found.append(body);times.append(t)
        if tuple(found)!=expected or times!=sorted(times) or len(set(times))!=len(times):
            raise ValueError('writable receipt markers changed or ambiguous')
        return times
    meta()
    v=json.loads(get('runs/'+str(WRITABLE_RUN)+'/jobs?filter=all&per_page=100',META_CAP))
    jobs=v.get('jobs')
    if v.get('total_count')!=3 or not isinstance(jobs,list) or len(jobs)!=3:
        raise ValueError('ambiguous writable job inventory')
    expected={WRITABLE_ROUTE_JOB:('route','success'),WRITABLE_JOB:('qualification','success'),WRITABLE_SKIPPED_JOB:('review','skipped')}
    by_id={}
    for job in jobs:
        jid=job.get('id')
        if jid not in expected or jid in by_id or (job.get('name'),job.get('conclusion'))!=expected[jid] or job.get('run_id')!=WRITABLE_RUN or job.get('head_sha')!=WRITABLE_SOURCE or job.get('run_attempt')!=1 or job.get('status')!='completed':
            raise ValueError('historical writable job differs')
        by_id[jid]=job
    route_times=markers(by_id[WRITABLE_ROUTE_JOB],'Classify actual push from Git commit metadata',3,('WRITABLE_PUSH_ROUTE=qualification',),('WRITABLE_PUSH_ROUTE',),181)
    times=markers(by_id[WRITABLE_JOB],'Separate authorized single writable retry',5,WRITABLE_MARKERS,WRITABLE_PREFIXES,421)
    if route_times[-1]>=times[0] or (times[7]-times[1]).total_seconds()>300:
        raise ValueError('writable allocation/termination chronology differs')
    result=json.loads(WRITABLE_MARKERS[6].split('=',1)[1])
    meta()
    remaining(deadline)
    return {'run_id':WRITABLE_RUN,'job_id':WRITABLE_JOB,'source':WRITABLE_SOURCE,
        'sandbox_id':WRITABLE_VM,'generation':result['generation'],
        'manifest_sha256':result['manifest_sha256'],'logical_sha256':result['identity']['prepared_source_sha256'],
        'logical_bytes':67108864,'encoded_bytes':result['encoded_bytes'],'donor_views':5,
        'effective_writable_mount':True,'terminated':True,'independent_recovery':True,
        'synthetic_only':True,'wire_quota_verified':False}
