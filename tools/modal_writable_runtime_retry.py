"""Dormant distinct writable qualification; no execution without fresh approval."""
from decimal import Decimal
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from time import monotonic
from urllib.request import Request,urlopen

from modal_changed_layer import remaining,GIB,MIB
from modal_dependency_ingress import owner_gate
from modal_qualification_admission import check_event,rates_per_second,ROOT_IMAGE
from modal_qualification_budget import check_compute_budget
from modal_prepare_once import text_exec,verify_idle,bill,absent
from modal_vm_qualification import inspect_provider,VOLUME
from modal_existing_input_evidence import read_bounded
from modal_next_preparation_admission import verify_prior_attempts
from modal_authenticated_recovery import authenticate_readonly_runtime,READONLY_VM
from modal_compact_runtime import single_volume_mount
from modal_compact_execution import source_bundle,SOURCE_CAP,TOOLS
from modal_compact_provider import ProviderReader
from modal_compact_layer import recover
from modal_checkpoint_transport import prefix,ScopedMountStore
from modal_writable_runtime_retry_probe import GEN,SIZE,CAP,PERSISTENCE_LIMIT,TRANSFER_LIMIT,plan_for,validate_result,fixture_image

from modal_writable_push_route import APPROVAL, route
CONSUMED_GEN='layer-compact-dedup-qualification-20261204-corrected-once'
FAILED_VM='sb-01M91CZXKHPFWPHPHGRQSAC26E'
FAILED_GEN='layer-compact-dedup-qualification-20261204-once'
WORKFLOW='.github/workflows/andarium-writable-runtime-retry.yml'
SOURCE='tools/modal_writable_runtime_retry.py'
GUEST='tools/modal_writable_runtime_retry_probe.py'
HANDOFF='docs/MODAL_ANDROID17_READINESS_HANDOFF.md'
TIMEOUT=300
NAME='andarium-writable-runtime-20261204-routing-fixed-once'
# No owner evidence or authorization is embedded in this candidate.
# Only a future authorization-only commit can enable the single-use path.
EVIDENCE=None

def load_approval(root,env):
    check_event(env)
    path=root/APPROVAL
    if path.is_symlink() or not path.is_file() or not 0<path.stat().st_size<=4096:
        raise ValueError('distinct fresh writable retry authorization absent')
    raw=path.read_bytes()
    doc=json.loads(raw)
    if not isinstance(doc,dict) or set(doc)!={'schema','reviewed_source','generation','authorized_vm_count','max_seconds','max_credit_usd','out_of_pocket_limit_usd','persistent_limit_bytes','transfer_limit_bytes','dashboard'}:
        raise ValueError('unexpected retry authorization schema')
    for k,v in {'schema':1,'authorized_vm_count':1,'max_seconds':300,'max_credit_usd':1,'out_of_pocket_limit_usd':0,'persistent_limit_bytes':PERSISTENCE_LIMIT,'transfer_limit_bytes':TRANSFER_LIMIT}.items():
        if type(doc[k]) is not int or doc[k]!=v:raise ValueError('retry authorization differs: '+k)
    if doc['generation']!=GEN or not isinstance(doc['reviewed_source'],str) or not re.fullmatch(r'[0-9a-f]{40}',doc['reviewed_source']):
        raise ValueError('exact reviewed source and new generation required')
    return doc,raw

def single_use(root,env):
    if route(root,env)!='qualification':
        raise ValueError('credential-free push routing did not authorize qualification')
    doc,raw=load_approval(root,env)
    parent=doc['reviewed_source']
    sha=env.get('GITHUB_SHA','')
    if not re.fullmatch(r'[0-9a-f]{40}',sha):
        raise ValueError('exact source required')
    def git(*args):
        return subprocess.check_output(['git','-C',str(root),*args],timeout=15).decode().strip()
    if git('rev-list','--parents','-n','1',sha).split()!=[sha,parent]:
        raise ValueError('reviewed parent differs')
    if set(git('diff-tree','--no-commit-id','--name-status','-r',sha).splitlines())!={
        'A\t'+APPROVAL}:
        raise ValueError('unexpected authorization commit contents')
    if subprocess.check_output(['git','-C',str(root),'show',sha+':'+APPROVAL],timeout=15)!=raw:
        raise ValueError('authorization bytes differ from reviewed commit')
    if git('rev-parse','HEAD')!=sha or git('diff','--name-only','HEAD','--'):
        raise ValueError('checkout drift')
    event=json.loads(Path(env['GITHUB_EVENT_PATH']).read_text())
    if (event.get('before'),event.get('after'),event.get('ref'),event.get('forced'))!=(parent,sha,'refs/heads/build/modal-android17-readiness',False):
        raise ValueError('not the exact original nonforce push')
    url='https://api.github.com/repos/SeanEmcee/SeanEmcee-Andarium-Red/actions/workflows/'+WORKFLOW.rsplit('/',1)[-1]+'/runs?event=push&head_sha='+sha+'&per_page=100'
    req=Request(url,headers={'Authorization':'Bearer '+env['GH_TOKEN'],'Accept':'application/vnd.github+json'})
    with urlopen(req,timeout=15) as response:
        raw=response.read(512*1024+1)
    if len(raw)>512*1024:raise ValueError('workflow history bound exceeded')
    obj=json.loads(raw)
    rows=obj.get('workflow_runs')
    if obj.get('total_count')!=1 or not isinstance(rows,list) or len(rows)!=1:
        raise ValueError('single-use workflow history ambiguous')
    row=rows[0]
    if (str(row.get('id')),row.get('run_attempt'),row.get('head_sha'),row.get('event'))!=(env['GITHUB_RUN_ID'],1,sha,'push'):
        raise ValueError('original workflow identity differs')
    return sha,doc['dashboard']

def capacity(end):
    owner_gate(EVIDENCE,end)
    return plan_for(EVIDENCE['storage_upper_bytes'],EVIDENCE['egress_upper_bytes'])

def spend(w,initial,reserve):
    current=bill(w)
    # Preserve previous $7 plus both consumed $1 qualifications,
    # even if delayed meter is zero.
    if current<initial or current-initial+reserve>Decimal(1) or max(current,Decimal('1.61507752'))+Decimal(9)+reserve>Decimal(30):
        raise ValueError('combined qualification spending exposure exceeded')
    return current

def staged_files():
    here=Path(__file__).resolve().parent
    files=source_bundle(here)
    p=here/Path(GUEST).name
    if p.is_symlink() or not p.is_file():raise ValueError('qualification source missing')
    files[p.name]=p.read_bytes()
    if any(not raw for raw in files.values()) or sum(map(len,files.values()))>SOURCE_CAP:
        raise ValueError('combined guest delivery cap exceeded')
    return files

def deliver(sb,files,end):
    here=Path(__file__).resolve().parent
    for name,raw in files.items():
        remaining(end)
        p=here/name
        if p.read_bytes()!=raw:raise ValueError('reviewed guest source drift')
        target=str(TOOLS/name)
        sb.filesystem.copy_from_local(p,target)
        if text_exec(sb,['sha256sum',target],end,256).split()!=[hashlib.sha256(raw).hexdigest(),target]:
            raise ValueError('delivered qualification source differs')
    print('WRITABLE_QUALIFICATION_SOURCE_BYTES='+str(sum(map(len,files.values()))),flush=True)

def execute(modal,w,app,volume,root,plan,initial,reserve,files,deadline):
    # Provider hard deadline 300 seconds; reserve 60 seconds of the
    # controller deadline for independent readback after termination.
    mounts=single_volume_mount(volume,expected_id=volume.object_id)
    writer_end=deadline-60
    remaining(writer_end)
    sb=None;sid=None
    try:
        try:
            sb=modal.Sandbox.create('sleep','infinity',app=app,image=root,name=NAME,
                cpu=(8,8),memory=(65536,65536),runtime='vm',timeout=TIMEOUT,
                block_network=True,volumes=mounts,secrets=[])
            sid=sb.object_id
            if not isinstance(sid,str) or not re.fullmatch(r'sb-[A-Za-z0-9]+',sid):
                raise ValueError('ambiguous qualification sandbox identity')
            print('WRITABLE_QUALIFICATION_SANDBOX_ID='+sid,flush=True)
            deliver(sb,files,writer_end)
            seconds=min(180,int(remaining(writer_end))-5)
            if seconds<30:raise ValueError('insufficient writer deadline')
            output=text_exec(sb,['python3','-B',str(TOOLS/Path(GUEST).name),str(seconds),
                       str(plan.storage_used),str(plan.egress_used)],writer_end,16384)
            for line in output.splitlines():
                if line.startswith('WRITABLE_MOUNT_DIAGNOSTIC='):print(line,flush=True)
            rows=[line.removeprefix('WRITABLE_QUALIFICATION_LOCAL_RESULT=') for line in output.splitlines() if line.startswith('WRITABLE_QUALIFICATION_LOCAL_RESULT=')]
            if len(rows)!=1:raise ValueError('ambiguous qualification result')
            result=validate_result(json.loads(rows[0]))
            print('WRITABLE_QUALIFICATION_LOCAL_RESULT='+json.dumps(result,sort_keys=True,separators=(',',':')),flush=True)
        finally:
            if sb is not None:
                if not sid or sb.object_id!=sid:raise ValueError('writer identity changed')
                if sb.poll() is None:sb.terminate(wait=True)
                if type(sb.poll()) is not int:raise ValueError('qualification termination unverified')
                print('WRITABLE_QUALIFICATION_TERMINATED='+sid,flush=True)
            verify_idle()
            if list(modal.Sandbox.list()):raise ValueError('active sandbox after qualification')
        spend(w,initial,reserve)
        remaining(deadline)
        # New independent SDK handle, no writer mount cache, no new VM.
        reader_volume=modal.Volume.from_name(VOLUME,environment_name='main',create_if_missing=False)
        reader_volume.hydrate()
        if reader_volume.object_id!=volume.object_id:raise ValueError('independent reader identity differs')
        reader=ProviderReader(reader_volume,GEN,plan,deadline)
        with tempfile.TemporaryDirectory(prefix='andarium-qualification-readback-') as td:
            count=recover(reader,GEN,result['identity'],result['manifest_sha256'],
                          Path(td)/'recovered.ext4',SIZE,CAP,deadline,
                          expected_count=result['encoded_bytes'])
        print('WRITABLE_QUALIFICATION_INDEPENDENT_FULL_READBACK_BYTES='+str(SIZE)+' ENCODED_BYTES='+str(count),flush=True)
    finally:
        # Reconcile even after an ambiguous create or failed readback.
        try:
            verify_idle()
            if list(modal.Sandbox.list()):raise ValueError('qualification inventory not idle')
        finally:
            current=spend(w,initial,reserve)
            print('WRITABLE_QUALIFICATION_FINAL_METER_USD='+str(current)+' OBSERVED_DELTA_USD='+str(current-initial),flush=True)
    remaining(deadline)
    print('WRITABLE_RUNTIME_QUALIFICATION_PASS; SYNTHETIC_ONLY; FULL_PREPARATION_LOCKED',flush=True)

def main():
    rootdir=Path(__file__).resolve().parent.parent
    global EVIDENCE
    sha,EVIDENCE=single_use(rootdir,os.environ)
    plan=capacity(monotonic()+TIMEOUT+90)
    authenticate_readonly_runtime(monotonic()+60)
    files=staged_files()
    for name,raw in files.items():
        if subprocess.check_output(['git','-C',str(rootdir),'show',sha+':tools/'+name],timeout=15)!=raw:
            raise ValueError('source not exact reviewed commit')
    import modal
    if importlib.metadata.version('modal')!='1.6.4':raise ValueError('SDK drift')
    w=modal.Workspace.from_context();w.hydrate()
    if w.name!='seanemcee':raise ValueError('workspace identity differs')
    app=inspect_provider(modal);verify_idle()
    initial=bill(w)
    cpu,ram=rates_per_second(w.billing.rates())
    reserve,_=check_compute_budget(metered=initial,billed=Decimal(0),
        eligible_remaining=Decimal(30)-initial,cpu_rate=cpu,ram_rate=ram)
    if max(initial,Decimal('1.61507752'))+Decimal(10)>30:raise ValueError('monthly reserve unavailable')
    vol=modal.Volume.from_name(VOLUME,environment_name='main',create_if_missing=False);vol.hydrate()
    if not isinstance(vol.object_id,str) or not vol.object_id.startswith('vo-'):raise ValueError('Volume identity missing')
    verify_prior_attempts(lambda key,cap:read_bounded(vol,key,cap),lambda vm:modal.Sandbox.from_id(vm).poll())
    for previous in (READONLY_VM,FAILED_VM):
        handle=modal.Sandbox.from_id(previous)
        if handle.object_id!=previous or type(handle.poll()) is not int:
            raise ValueError('previous qualification termination not confirmed')
    # Failed namespace is forensic and must not be reused or removed.
    absent(vol,prefix(FAILED_GEN))
    absent(vol,prefix(CONSUMED_GEN))
    root=modal.Image.from_id(ROOT_IMAGE)
    if root.object_id!=ROOT_IMAGE:raise ValueError('pinned existing image differs')
    absent(vol,prefix(GEN))
    if capacity(monotonic()+TIMEOUT+90)!=plan:raise ValueError('capacity changed')
    spend(w,initial,reserve)
    verify_idle()
    if list(modal.Sandbox.list()):raise ValueError('active sandbox at admission')
    if single_use(rootdir,os.environ)!=(sha,EVIDENCE):raise ValueError('authorization drift')
    capacity(monotonic()+TIMEOUT+90)
    print('WRITABLE_QUALIFICATION_ADMISSION_PASS RESERVE_USD='+str(reserve)+' PERSISTENT_RESERVE_BYTES='+str(plan.remote_bytes)+' TRANSFER_RESERVE_BYTES='+str(plan.transfer_reserve),flush=True)
    execute(modal,w,app,vol,root,plan,initial,reserve,files,monotonic()+TIMEOUT)

def selftest():
    from unittest.mock import patch
    from modal_compact_provider import GEN as PRODUCTION
    from modal_isolated_prepare import KERNEL_SHA
    from modal_writable_runtime_retry_probe import KERNEL,mount_diagnostic
    from modal_writable_runtime_probe import GEN as ORIGINAL
    from modal_changed_layer import mount_rows
    assert GEN not in (PRODUCTION,ORIGINAL,CONSUMED_GEN) and KERNEL!=KERNEL_SHA
    plan=plan_for(146*GIB,0)
    assert plan.remote_bytes==12*MIB+12288 and plan.transfer_reserve==80*MIB+49152
    for s,e in ((150*GIB,0),(0,GIB)):
        try:plan_for(s,e)
        except ValueError:pass
        else:raise AssertionError('unsafe absolute capacity accepted')
    root=Path(__file__).resolve().parent.parent
    env={'GITHUB_ACTIONS':'true','GITHUB_REPOSITORY':'SeanEmcee/SeanEmcee-Andarium-Red',
         'GITHUB_REF':'refs/heads/build/modal-android17-readiness','GITHUB_EVENT_NAME':'push','GITHUB_RUN_ATTEMPT':'1'}
    try:load_approval(root,env)
    except ValueError:pass
    else:raise AssertionError('dormant path unexpectedly authorized')
    # Fresh schema fixture in a temporary local directory, never repo approval.
    with tempfile.TemporaryDirectory() as td:
        temp=Path(td);path=temp/APPROVAL;path.parent.mkdir()
        doc={'schema':1,'reviewed_source':'a'*40,'generation':GEN,'authorized_vm_count':1,
             'max_seconds':300,'max_credit_usd':1,'out_of_pocket_limit_usd':0,
             'persistent_limit_bytes':PERSISTENCE_LIMIT,'transfer_limit_bytes':TRANSFER_LIMIT,'dashboard':{}}
        path.write_text(json.dumps(doc))
        assert load_approval(temp,env)[0]==doc
        for key,value in (('generation',ORIGINAL),('authorized_vm_count',2),('max_seconds',301),('max_credit_usd',2),
                          ('out_of_pocket_limit_usd',1),('persistent_limit_bytes',PERSISTENCE_LIMIT+1),('transfer_limit_bytes',TRANSFER_LIMIT+1)):
            path.write_text(json.dumps(doc|{key:value}))
            try:load_approval(temp,env)
            except ValueError:pass
            else:raise AssertionError('invalid retry approval accepted: '+key)
    files=staged_files()
    assert Path(GUEST).name in files and sum(map(len,files.values()))<=SOURCE_CAP
    # New diagnostic-specific test on an actual local stacked writable root.
    with tempfile.TemporaryDirectory(prefix='andarium-retry-diag-') as td:
        root=Path(td).resolve()
        hidden=root/'hidden';visible=root/'visible';target=root/'target'
        for p in (hidden,visible,target):p.mkdir()
        def command(*args):subprocess.run(args,check=True,timeout=10)
        depth=0
        try:
            command('mount','--bind',str(hidden),str(target));depth+=1
            command('mount','--bind',str(visible),str(target));depth+=1
            assert len(mount_rows(target))==2
            mount_diagnostic(target,'fixture-before-generation')
            command('mount','-o','remount,bind,ro',str(target))
            try:mount_diagnostic(target,'fixture-rejected-readonly')
            except ValueError:pass
            else:raise AssertionError('diagnostic bypassed read-only rejection')
        finally:
            while depth:
                command('umount',str(target));depth-=1
    print('WRITABLE_RETRY_DORMANT_AUTHORIZATION_BOUNDS_AND_DIAGNOSTICS_PASS',flush=True)

if __name__=='__main__':
    import sys
    if sys.argv[1:]==['--selftest']:selftest()
    elif sys.argv[1:]==['--once']:main()
    else:raise SystemExit('explicit single-use qualification command required')
