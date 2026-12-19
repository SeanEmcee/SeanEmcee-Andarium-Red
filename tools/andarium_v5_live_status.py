"""Read only selected counters from the one existing V5 writer. No new compute allocation."""
import json
import os
from pathlib import Path
import sys
from datetime import datetime,timezone

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from modal_compact_credit_budget import number, observation, validate_observation

# Observation 1
NAME = 'andarium-v5-9051626-1001'
MARKERS = ('ANDARIUM_SOONG_HOST_SOURCE_INSTRUMENTED','ANDARIUM_SOONG_HOST_SOURCE_RESTORED','ANDARIUM_SOONG_RUNTIME_LIMIT_ACTIVE',
           'V5_NETWORK PROBE FALLBACK','V5_TUNNELS_INIT_ONLY','V5_NETWORK PROBE PASS','V5_NETWORK CHILD PASS','V5_NETWORK INSIDE PASS',
           'V5_COMMIT_READ','V5_LFS_INPUT','LOCAL_SEALED_LFS_DELIVERED_BYTES','V5_INHERITED_LOCKS_ISOLATED','V5_GIT_MARKER','V5_DETACHED_HEADS_VERIFIED','V5_DETACHED_HEADS_PRESERVED',
           'V5_REPO_TAG_COUNTS','V5_REPO_SYNC_EXIT',
           'V5_REPO_EVENT_PASS','V5_REPO_SYNC_BEGIN','V5_REPO_SYNC_PASS',
           'V5_PROJECT_CHECKOUT_VERIFIED','V5_PROJECT_CHECKOUT_PRESENT','V5_COMPILER_STARTED','ACTUAL_PINNED_REPO_LOCAL_ONLY_SYNC_PASS',
           'GUEST_PREFLIGHT_INPUT_RECEIPTS_PASS','GUEST_PREFLIGHT_PINNED_PROJECTS_PASS','ACTUAL_MODAL_MOUNT_AND_CAPACITY_PREFLIGHT_PASS',
           'ACTUAL_OFFLINE_PINNED_KERNEL_DELIVERY_PASS','V5_PROJECT_INPUT_PASS',
           'PINNED_GIT_INVENTORY_BEGIN','PINNED_GIT_BLOBS','RETAINED_GIT_BLOB_DELIVERY_PASS',
           'OFFLINE_RETAINED_GIT_BYTES_DELIVERED','OFFLINE_EXISTING_REPO_CONTROL_AND_BASE_PINS_PASS',
           'OFFLINE_REAL_REPO_LOCAL_SYNC_AND_PINS_PASS','OFFLINE_LFS_FILES_VERIFIED',
           'ISOLATED_ORIGINAL_PRODUCER_PASS','ACTUAL_DETACHED_LAYER_IDENTITY',
           'ISOLATED_RESTORED_ORIGINAL_PRODUCER_PASS','COMPILED_RED_ANDROID17_UNSIGNED_PROOF')
PHASES = ('status','ls-tree','cat-file','rev-parse','checkout','read-tree','lfs','diff-files','update-index')
PROCS = ('git','python3','java','ninja','soong_build','clang','clang++','rustc','ld.lld','bash')
PROGRAM = r"""
import json,os,re,stat,sys,time
from pathlib import Path
markers,names,phases = json.loads(sys.argv[1])
# Resolve only a running git-status process to its public manifest ordinal.
# No log payloads, arbitrary path strings or file contents leave the VM.
def ordinal(entry):
    import hashlib,xml.etree.ElementTree as ET
    base='/work/aosp17/'
    cwd=os.readlink(entry/'cwd')
    if base not in cwd:return 0
    cwd=base+cwd.split(base,1)[1]
    filename=entry/'root/work/companions/Kernarium/android/lineage-24/metadata/base-manifest.xml'
    with filename.open('rb') as f:
        data=f.read(2097153)
    if hashlib.sha256(data).hexdigest()!='23b230a34a672b664c6f7e7d1d69b3aa503339acc2330471a4bcf2be3020c6dc':
        return 0
    for i,p in enumerate(ET.fromstring(data).iter('project'),1):
        if cwd==base+(p.get('path') or p.get('name')):return i
    return 0
def sample():
    fd=os.open('/andarium-v5-compiler.log',os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as f:
        st=os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode): raise ValueError()
        head=f.read(2**21)
        if st.st_size>2**21:
            f.seek(max(2**21,st.st_size-2**18))
            head+=f.read(2**18)
    rows=head.splitlines()
    result={m:sum(x.startswith(m.encode()) for x in rows) for m in markers}
    result['missing_reports']=sum(bool(re.match(rb'^PINNED_GIT_BLOBS .* missing=[1-9]',x)) for x in rows)
    result['lfs_verified']=sum(x.startswith(b'LFS_PROJECT_VERIFIED ') for x in rows)
    tasks=re.findall(rb'\[\s*(?:[0-9]{1,3}%\s+)?(\d{1,9})/\s*(\d{1,9})\]',head)
    if tasks:
        result['completed'],result['tasks']=map(int,tasks[-1])
    result['log_bytes']=st.st_size
    result['age_seconds']=max(0,int(time.time()-st.st_mtime))
    fs=os.statvfs('/')
    result['free_mib']=fs.f_bavail*fs.f_frsize//2**20
    for entry in Path('/proc').iterdir():
        if not entry.name.isdigit():continue
        try:
            name=(entry/'comm').read_bytes()[:32].decode('ascii','ignore').strip()
            if name in names:
                result[name]=result.get(name,0)+1
                if name=='soong_build':
                    for line in (entry/'status').read_bytes().splitlines():
                        if line.startswith(b'VmRSS:'):
                            result['soong_rss_kib']=int(line.split()[1])
                if name=='git':
                    with (entry/'cmdline').open('rb') as cmd:
                        args=cmd.read(1024).split(b'\0')
                    for phase in phases:
                        if phase.encode() in args[1:14]:
                            if phase=='status':
                                n=ordinal(entry)
                                if n:
                                    result['active_first']=min(n,result.get('active_first',n))
                                    result['active_last']=max(n,result.get('active_last',n))
                            key='git_'+phase
                            result[key]=result.get(key,0)+1
                            break
                counters=(entry/'io').read_bytes()[:512]
                for key in ('rchar','wchar'):
                    v=re.search(rb'^'+key.encode()+rb': (\d+)',counters,re.M)
                    if v:result[key]=result.get(key,0)+int(v[1])
        except OSError: pass
    print(json.dumps(result))
sample()
time.sleep(12)
sample()
"""


def require(ok):
    if not ok:
        raise ValueError('unverified status')


def main(modal):
    require(modal.__version__=='1.6.4' and os.environ['MODAL_ENVIRONMENT']=='main'
            and datetime.now(timezone.utc).date().isoformat()=='2026-12-19')
    w=modal.Workspace.from_context()
    w.hydrate()
    require(w.name=='seanemcee')
    def check():
        obs=validate_observation(observation(w.billing.summary(cycle='2026-12')))
        require(number(obs['billed'])==0 and number(obs['gross'])<30 and number(obs['compute_upper'])<number('23.28'))
        print('ZERO_BILLED_COMPUTE_UPPER',number(obs['compute_upper']),flush=True)
    check()
    sb=modal.Sandbox.from_name('andarium-red-snapshot-validation',NAME,environment_name='main')
    import re
    from andarium_v5_graph import HISTORY
    writer=sb.object_id
    require(re.fullmatch(r'sb-[A-Za-z0-9]+',writer) and writer not in HISTORY)
    print('CORRECTED_WRITER',writer,flush=True)
    if sb.poll() is not None:
        print('WRITER_ENDED')
        return
    require([s.object_id for s in modal.Sandbox.list()]==[writer])
    p=sb.exec('python3','-I','-B','-S','-c',PROGRAM,json.dumps([MARKERS,PROCS,PHASES]),timeout=22)
    result=''
    for item in p.stdout:
        result+=item
        require(len(result)<4096)
    require(p.wait()==0 and len(result.splitlines())==2)
    allowed={'git_'+p for p in PHASES}|set(MARKERS+PROCS+('active_first','active_last','missing_reports','lfs_verified','completed','tasks','log_bytes','age_seconds','free_mib','soong_rss_kib','rchar','wchar'))
    for line in result.splitlines():
        values=json.loads(line)
        require(set(values)<=allowed and all(type(v) is int and 0<=v<2**63 for v in values.values()))
        print('MEASURED',json.dumps({k:v for k,v in values.items() if v}))
    check()
    print('ACCOUNT_STILL_COVERED')


if __name__=='__main__':
    sys.path.append(str(Path(os.environ['RUNNER_TEMP'])/'observer'))
    import modal
    try:
        main(modal)
    except Exception as exc:
        raise SystemExit('STATUS_NOT_VERIFIED '+type(exc).__name__) from None
