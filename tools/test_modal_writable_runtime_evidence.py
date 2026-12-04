"""Authenticate the already completed actual writable runtime; no Modal access."""
import copy
import json
from time import monotonic
import modal_authenticated_recovery as a
import modal_compact_provider as p

def reject(fn):
    try:fn()
    except ValueError:return
    raise AssertionError('invalid writable prerequisite accepted')

def main():
    end=monotonic()+110
    observed={}
    def fetch(path,cap,deadline):
        if path not in observed:observed[path]=a.github_read(path,cap,deadline)
        return observed[path]
    proof=a.authenticate_writable_runtime(end,fetch=fetch)
    assert proof['sandbox_id']==a.WRITABLE_VM and proof['donor_views']==5
    assert proof['effective_writable_mount'] and proof['terminated'] and proof['independent_recovery']
    assert proof['logical_bytes']==67108864 and proof['encoded_bytes']==2110891
    assert proof['synthetic_only'] and not proof['wire_quota_verified']
    assert proof['generation']!=p.GEN
    run=a.ROOT+'runs/'+str(a.WRITABLE_RUN)
    jobs=run+'/jobs?filter=all&per_page=100'
    route=a.ROOT+'jobs/'+str(a.WRITABLE_ROUTE_JOB)+'/logs'
    logs=a.ROOT+'jobs/'+str(a.WRITABLE_JOB)+'/logs'
    def altered(key,data):
        return lambda path,cap,deadline:data if path==key else fetch(path,cap,deadline)
    def verify(key,data):
        return a.authenticate_writable_runtime(end,fetch=altered(key,data))
    meta=json.loads(observed[run])
    for change in ({'run_attempt':2},{'conclusion':'failure'},{'head_sha':'a'*40}):
        reject(lambda change=change:verify(run,json.dumps(meta|change).encode()))
    inventory=json.loads(observed[jobs])
    for jid,change in ((a.WRITABLE_ROUTE_JOB,{'conclusion':'failure'}),(a.WRITABLE_JOB,{'head_sha':'a'*40}),(a.WRITABLE_SKIPPED_JOB,{'conclusion':'success'})):
        wrong=copy.deepcopy(inventory)
        next(j for j in wrong['jobs'] if j['id']==jid).update(change)
        reject(lambda wrong=wrong:verify(jobs,json.dumps(wrong).encode()))
    for jid,step in ((a.WRITABLE_ROUTE_JOB,3),(a.WRITABLE_JOB,5)):
        wrong=copy.deepcopy(inventory)
        job=next(j for j in wrong['jobs'] if j['id']==jid)
        next(s for s in job['steps'] if s['number']==step)['conclusion']='failure'
        reject(lambda wrong=wrong:verify(jobs,json.dumps(wrong).encode()))
    reject(lambda:verify(route,observed[route].replace(b'WRITABLE_PUSH_ROUTE=qualification',b'WRITABLE_PUSH_ROUTE=review')))
    raw=observed[logs]
    for marker in a.WRITABLE_MARKERS:
        matches=[line for line in raw.splitlines() if line.endswith(marker.encode())]
        assert len(matches)==1
        changed=b'\n'.join(line for line in raw.splitlines() if line!=matches[0])
        reject(lambda changed=changed:verify(logs,changed))
        reject(lambda marker=matches[0]:verify(logs,raw+b'\n'+marker))
    wrong=raw.replace(b'ENCODED_BYTES=2110891',b'ENCODED_BYTES=2110892')
    assert wrong!=raw
    reject(lambda:verify(logs,wrong))
    # Historical proof cannot remove the independent transfer lock.
    reject(p.require_runtime_qualification)
    assert a.authenticate_writable_runtime(end)==proof
    print('AUTHENTICATED_ACTUAL_WRITABLE_RUNTIME_PASS; ALTERED_DUPLICATE_MISSING_RECEIPTS_REJECTED; TRANSFER_LOCK_PRESERVED',flush=True)

if __name__=='__main__':main()
