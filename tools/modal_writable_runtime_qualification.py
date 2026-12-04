"""One authorized writable fixture, no full preparation or retry."""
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
from modal_writable_runtime_probe import GEN,SIZE,CAP,PERSISTENCE_LIMIT,TRANSFER_LIMIT,plan_for,validate_result,fixture_image

PARENT='56571a4dcb50e60110c89d51d59b8f47aaf8f825'
WORKFLOW='.github/workflows/andarium-writable-runtime-qualification.yml'
SOURCE='tools/modal_writable_runtime_qualification.py'
GUEST='tools/modal_writable_runtime_probe.py'
HANDOFF='docs/MODAL_ANDROID17_READINESS_HANDOFF.md'
TIMEOUT=300
NAME='andarium-writable-runtime-20261204-once'
# Conservative earlier minute than owner confirmation, no future timestamp
# or automatic refresh. Actual quantities confirmed unchanged by owner.
EVIDENCE={'workspace':'seanemcee','observed_utc':'2026-12-04T20:43:00+00:00',
 'storage_upper_bytes':156873680487,'egress_upper_bytes':10737419,
 'storage_allowance_bytes':1024*GIB,'egress_allowance_bytes':1024*GIB,
 'included_compute_usd':30,'monthly_limit_usd':30,'out_of_pocket_limit_usd':0}

def single_use(root,env):
    check_event(env)
    sha=env.get('GITHUB_SHA','')
    if not re.fullmatch(r'[0-9a-f]{40}',sha):
        raise ValueError('exact source required')
    def git(*args):
        return subprocess.check_output(['git','-C',str(root),*args],timeout=15).decode().strip()
    if git('rev-list','--parents','-n','1',sha).split()!=[sha,PARENT]:
        raise ValueError('reviewed parent differs')
    if set(git('diff-tree','--no-commit-id','--name-status','-r',sha).splitlines())!={
        'A\t'+SOURCE,'A\t'+GUEST,'A\t'+WORKFLOW,'M\t'+HANDOFF}:
        raise ValueError('unexpected authorization commit contents')
    if git('rev-parse','HEAD')!=sha or git('diff','--name-only','HEAD','--'):
        raise ValueError('checkout drift')
    event=json.loads(Path(env['GITHUB_EVENT_PATH']).read_text())
    if (event.get('before'),event.get('after'),event.get('ref'),event.get('forced'))!=(PARENT,sha,'refs/heads/build/modal-android17-readiness',False):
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
    return sha

def capacity(end):
    owner_gate(EVIDENCE,end)
    return plan_for(EVIDENCE['storage_upper_bytes'],EVIDENCE['egress_upper_bytes'])

def spend(w,initial,reserve):
    current=bill(w)
    # Preserve previous $7 conservative exposure plus $1 for the just
    # completed read-only qualification, even if delayed meter is zero.
    if current<initial or current-initial+reserve>Decimal(1) or max(current,Decimal('1.61507752'))+Decimal(8)+reserve>Decimal(30):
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
                       str(plan.storage_used),str(plan.egress_used)],writer_end,4096)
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
    sha=single_use(rootdir,os.environ)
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
    if max(initial,Decimal('1.61507752'))+Decimal(9)>30:raise ValueError('monthly reserve unavailable')
    vol=modal.Volume.from_name(VOLUME,environment_name='main',create_if_missing=False);vol.hydrate()
    if not isinstance(vol.object_id,str) or not vol.object_id.startswith('vo-'):raise ValueError('Volume identity missing')
    verify_prior_attempts(lambda key,cap:read_bounded(vol,key,cap),lambda vm:modal.Sandbox.from_id(vm).poll())
    status=modal.Sandbox.from_id(READONLY_VM).poll()
    if type(status) is not int:raise ValueError('previous read-only probe termination not confirmed')
    root=modal.Image.from_id(ROOT_IMAGE)
    if root.object_id!=ROOT_IMAGE:raise ValueError('pinned existing image differs')
    absent(vol,prefix(GEN))
    if capacity(monotonic()+TIMEOUT+90)!=plan:raise ValueError('capacity changed')
    spend(w,initial,reserve)
    verify_idle()
    if list(modal.Sandbox.list()):raise ValueError('active sandbox at admission')
    single_use(rootdir,os.environ)
    capacity(monotonic()+TIMEOUT+90)
    print('WRITABLE_QUALIFICATION_ADMISSION_PASS RESERVE_USD='+str(reserve)+' PERSISTENT_RESERVE_BYTES='+str(plan.remote_bytes)+' TRANSFER_RESERVE_BYTES='+str(plan.transfer_reserve),flush=True)
    execute(modal,w,app,vol,root,plan,initial,reserve,files,monotonic()+TIMEOUT)

def selftest():
    from modal_compact_layer import capture
    from modal_compact_provider import GEN as PRODUCTION
    from modal_isolated_prepare import KERNEL_SHA
    from modal_writable_runtime_probe import KERNEL
    assert GEN!=PRODUCTION and KERNEL!=KERNEL_SHA
    plan=plan_for(EVIDENCE['storage_upper_bytes'],EVIDENCE['egress_upper_bytes'])
    assert plan.remote_bytes==12*MIB+12288 and plan.transfer_reserve==80*MIB+49152
    for s,e in ((150*GIB,0),(0,GIB)):
        try:plan_for(s,e)
        except ValueError:pass
        else:raise AssertionError('unsafe absolute capacity accepted')
    files=staged_files()
    assert Path(GUEST).name in files and sum(map(len,files.values()))<=SOURCE_CAP
    with tempfile.TemporaryDirectory(prefix='andarium-writable-fixture-') as td:
        root=Path(td).resolve()
        for name in ('scratch','store'):(root/name).mkdir()
        end=monotonic()+60
        image,ident=fixture_image(root,end)
        with ScopedMountStore(root/'store',GEN,plan.remote_bytes) as store:
            seal,count=capture(store,GEN,ident,image,SIZE,CAP,plan.remote_bytes,end,scratch=root/'scratch')
        result=validate_result({'generation':GEN,'identity':ident,'manifest_sha256':seal,'encoded_bytes':count,'donor_views':5})
        assert 0<result['encoded_bytes']<=CAP
        print('EXACT_WRITABLE_QUALIFICATION_FIXTURE_AND_CAP_PASS encoded_bytes='+str(count),flush=True)

if __name__=='__main__':
    import sys
    if sys.argv[1:]==['--selftest']:selftest()
    elif sys.argv[1:]==['--once']:main()
    else:raise SystemExit('explicit single-use qualification command required')
