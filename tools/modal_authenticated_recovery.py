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
    if not re.fullmatch(r'repos/SeanEmcee/SeanEmcee-Andarium-Red/actions/(?:runs/[1-9][0-9]*(?:/jobs\?filter=all&per_page=100)?|jobs/[1-9][0-9]*/logs)',path):
        raise ValueError('unreviewed GitHub evidence endpoint')
    p=subprocess.run(['gh','api','--hostname','github.com','--method','GET',path],
                     check=True,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                     timeout=min(30,remaining(deadline)))
    remaining(deadline)
    if not 0<len(p.stdout)<=cap:
        raise ValueError('GitHub evidence response outside byte bound')
    return p.stdout


def authenticate(run_id,source,generation,ident,seal,size,read_receipt,deadline,*,fetch=github_read,compact_cap=None):
    """Authenticate successful exact run/job and return existing restore gate input.

    The caller supplies the independently reviewed source SHA and run ID,
    and a bounded reader of the exact retained candidate receipts. This is
    not full payload readback or a substitute for fresh restore authorization.
    """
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
