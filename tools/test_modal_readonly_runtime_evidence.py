"""Authenticate the already completed actual provider run; no Modal access."""
import json
from time import monotonic
from unittest.mock import patch
import modal_authenticated_recovery as a
import modal_compact_provider as p

def reject(fn):
    try:fn()
    except ValueError:return
    raise AssertionError('unqualified runtime evidence accepted')

def main():
    end=monotonic()+90
    observed={}
    def fetch(path,cap,deadline):
        if path not in observed:observed[path]=a.github_read(path,cap,deadline)
        return observed[path]
    proof=a.authenticate_readonly_runtime(end,fetch=fetch)
    assert proof['sandbox_id']==a.READONLY_VM and proof['donor_views']==5
    assert proof['readonly_mount'] and proof['terminated'] and proof['private_namespace']
    assert proof['writable_checkpoint'] is False and proof['wire_quota_verified'] is False
    run=a.ROOT+'runs/'+str(a.READONLY_RUN)
    jobs=run+'/jobs?filter=all&per_page=100'
    logs=a.ROOT+'jobs/'+str(a.READONLY_JOB)+'/logs'
    def altered(key,data):
        return lambda path,cap,deadline:data if path==key else fetch(path,cap,deadline)
    meta=json.loads(observed[run])
    for change in ({'run_attempt':2},{'conclusion':'failure'},{'head_sha':'a'*40}):
        reject(lambda change=change:a.authenticate_readonly_runtime(end,fetch=altered(run,json.dumps(meta|change).encode())))
    job=json.loads(observed[jobs])
    for step in job['jobs'][0]['steps']:
        if step['name']==a.READONLY_STEP:step['conclusion']='failure'
    reject(lambda:a.authenticate_readonly_runtime(end,fetch=altered(jobs,json.dumps(job).encode())))
    raw=observed[logs]
    for marker in (a.READONLY_MARKERS[0],a.READONLY_MARKERS[1],a.READONLY_MARKERS[2],a.READONLY_MARKERS[3],a.READONLY_MARKERS[4],a.READONLY_MARKERS[5]):
        # Remove matching real marker only by retaining all other log lines;
        # fixture markers may remain, but cannot satisfy the actual step.
        changed=b'\n'.join(line for line in raw.splitlines() if not line.endswith(marker.encode()))
        reject(lambda changed=changed:a.authenticate_readonly_runtime(end,fetch=altered(logs,changed)))
    live=[line for line in raw.splitlines() if line.endswith(a.READONLY_MARKERS[1].encode())]
    assert len(live)==1
    reject(lambda:a.authenticate_readonly_runtime(end,fetch=altered(logs,raw+b'\n'+live[0])))
    # Check the original live prerequisite directly with uncached authenticated
    # reads so the end-of-transaction run metadata is queried again.
    assert a.authenticate_readonly_runtime(end)==proof
    reject(p.require_runtime_qualification)
    print('AUTHENTICATED_ACTUAL_READONLY_RUNTIME_PREREQUISITE_PASS; FIXTURE_MARKERS_REJECTED; WRITABLE_LOCK_PRESERVED',flush=True)

if __name__=='__main__':main()
