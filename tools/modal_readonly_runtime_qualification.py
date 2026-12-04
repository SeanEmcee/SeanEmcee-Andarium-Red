"""One authorized five-minute read-only qualification; no persistent writes.

Do not call the historical qualifier (it writes Volume markers). The first
push run is the single-use transaction receipt; no workflow reruns or retry.
The compact preparation admission lock is independent and unchanged.
"""
from datetime import datetime,timezone
from decimal import Decimal
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import subprocess
from time import monotonic
from urllib.request import Request,urlopen

from modal_changed_layer import remaining,GIB
from modal_dependency_ingress import owner_gate
from modal_qualification_admission import check_event, rates_per_second, ROOT_IMAGE
from modal_qualification_budget import check_compute_budget
from modal_prepare_once import stage_tools,text_exec,verify_idle,bill
from modal_existing_input_evidence import SNAPSHOT,read_bounded
from modal_next_preparation_admission import verify_prior_attempts
from modal_vm_qualification import inspect_provider,VOLUME

PARENT='f4db0f8c34c785789abd11f36de4e2fd2557aeae'
WORKFLOW='.github/workflows/andarium-readonly-runtime-qualification.yml'
SOURCE='tools/modal_readonly_runtime_qualification.py'
GUEST='tools/modal_readonly_runtime_probe.py'
HANDOFF='docs/MODAL_ANDROID17_READINESS_HANDOFF.md'
# Rounded upward by one displayed unit; owner confirmed unchanged after
# 12:29 PST screenshot. The original freshness window is never extended.
EVIDENCE={'workspace':'seanemcee','observed_utc':'2026-12-04T20:29:00+00:00',
 'storage_upper_bytes':156873680487,'egress_upper_bytes':10737419,
 'storage_allowance_bytes':1024*GIB,'egress_allowance_bytes':1024*GIB,
 'included_compute_usd':30,'monthly_limit_usd':30,'out_of_pocket_limit_usd':0}
TIMEOUT=300
NAME='andarium-readonly-runtime-20261204-once'
EXPECTED={'effective_readonly':True,'donor_views':5,'snapshot_view':True,
          'private_namespace':True,'sample_verified':True,'manifest_projects':1239}

def capacity(evidence,deadline):
    owner_gate(evidence,deadline)
    # No persistent Volume changes or snapshots. Preserve 2 GiB and 32 MiB
    # conservative margins. All task network access blocked by provider.
    if evidence['storage_upper_bytes']+2*GIB>=150*GIB or evidence['egress_upper_bytes']+32*1024**2>=GIB:
        raise ValueError('absolute read-only qualification headroom unavailable')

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

def spend(w,initial,reserve):
    current=bill(w)
    if (current<initial or current-initial+reserve>Decimal(1) or
        max(current,Decimal('1.61507752'))+Decimal(7)+reserve>Decimal(30)):
        raise ValueError('combined read-only qualification exposure exceeded')
    return current

def execute(modal,w,app,volume,root,snapshot,initial,reserve,deadline):
    # Exactly one SDK create call, no controller retry, no persistent writes.
    selected=volume.with_mount_options(read_only=True,sub_path='/')
    if selected.object_id!=volume.object_id:
        raise ValueError('read-only mount identity changed')
    remaining(deadline)
    sb=None
    sid=None
    try:
        sb=modal.Sandbox.create('sleep','infinity',app=app,image=root,name=NAME,
            cpu=(8,8),memory=(65536,65536),runtime='vm',timeout=TIMEOUT,
            block_network=True,volumes={'/andarium-volume':selected},secrets=[])
        sid=sb.object_id
        if not isinstance(sid,str) or not re.fullmatch(r'sb-[A-Za-z0-9]+',sid):
            raise ValueError('ambiguous allocated sandbox identity')
        print('READ_ONLY_PROBE_SANDBOX_ID='+sid,flush=True)
        remaining(deadline)
        sb.mount_image('/base-source',snapshot)
        stage_tools(sb,deadline)
        p=Path(__file__).resolve().parent/'modal_readonly_runtime_probe.py'
        raw=p.read_bytes()
        if not 0<len(raw)<=64*1024:raise ValueError('probe source cap exceeded')
        target='/andarium-tools/'+p.name
        sb.filesystem.copy_from_local(p,target)
        if text_exec(sb,['sha256sum',target],deadline,256).split()!=[hashlib.sha256(raw).hexdigest(),target]:
            raise ValueError('guest probe source differs')
        seconds=min(180,int(remaining(deadline))-5)
        if seconds<15:raise ValueError('insufficient remaining runtime')
        output=text_exec(sb,['python3','-B',target,str(seconds)],deadline,4096)
        rows=[x.removeprefix('READ_ONLY_RUNTIME_PROBE=') for x in output.splitlines() if x.startswith('READ_ONLY_RUNTIME_PROBE=')]
        if len(rows)!=1 or json.loads(rows[0])!=EXPECTED:
            raise ValueError('read-only runtime evidence differs')
        remaining(deadline)
    finally:
        # Terminate only the exact created handle. Even ambiguous allocation
        # is reconciled through inventory and billing; never create again.
        try:
            if sb is not None:
                if sid is None or sb.object_id!=sid:
                    raise ValueError('sandbox identity changed before cleanup')
                if sb.poll() is None:sb.terminate(wait=True)
                if type(sb.poll()) is not int:
                    raise ValueError('sandbox termination not verified')
                print('READ_ONLY_PROBE_TERMINATION_VERIFIED',flush=True)
            verify_idle()
            if list(modal.Sandbox.list()):
                raise ValueError('active sandbox inventory after probe')
        finally:
            current=spend(w,initial,reserve)
            print('READ_ONLY_PROBE_FINAL_METER_USD='+str(current)+' OBSERVED_DELTA_USD='+str(current-initial),flush=True)
    print('READ_ONLY_RUNTIME_QUALIFICATION_PASS; NO_PERSISTENT_VOLUME_WRITES; FULL_PREPARATION_LOCKED',flush=True)

def main():
    rootdir=Path(__file__).resolve().parent.parent
    single_use(rootdir,os.environ)
    capacity(EVIDENCE,monotonic()+TIMEOUT+90)
    import modal
    if importlib.metadata.version('modal')!='1.6.4':
        raise ValueError('reviewed SDK drift')
    w=modal.Workspace.from_context();w.hydrate()
    if w.name!='seanemcee':raise ValueError('workspace identity differs')
    app=inspect_provider(modal);verify_idle()
    initial=bill(w)
    cpu,ram=rates_per_second(w.billing.rates())
    reserve,_=check_compute_budget(metered=initial,billed=Decimal(0),
        eligible_remaining=Decimal(30)-initial,cpu_rate=cpu,ram_rate=ram)
    vol=modal.Volume.from_name(VOLUME,environment_name='main',create_if_missing=False);vol.hydrate()
    if not isinstance(vol.object_id,str) or not vol.object_id.startswith('vo-'):
        raise ValueError('existing Volume identity missing')
    verify_prior_attempts(lambda key,cap:read_bounded(vol,key,cap),lambda vm:modal.Sandbox.from_id(vm).poll())
    root=modal.Image.from_id(ROOT_IMAGE);snapshot=modal.Image.from_id(SNAPSHOT)
    if root.object_id!=ROOT_IMAGE or snapshot.object_id!=SNAPSHOT:
        raise ValueError('pinned image identity differs')
    # Reserve $1 for the probe against existing monthly exposure. Current
    # gross delta + full compute reserve must remain within this $1.
    if max(initial,Decimal('1.61507752'))+Decimal(8)>30:
        raise ValueError('monthly qualification reserve unavailable')
    capacity(EVIDENCE,monotonic()+TIMEOUT+90)
    spend(w,initial,reserve)
    verify_idle()
    if list(modal.Sandbox.list()):raise ValueError('active sandbox at admission')
    single_use(rootdir,os.environ)
    capacity(EVIDENCE,monotonic()+TIMEOUT+90)
    print('READ_ONLY_PROBE_ADMISSION_PASS RESERVE_USD='+str(reserve),flush=True)
    execute(modal,w,app,vol,root,snapshot,initial,reserve,monotonic()+TIMEOUT)

def selftest():
    from types import SimpleNamespace as NS
    from unittest.mock import Mock,patch
    from contextlib import ExitStack
    import sys
    # No live calls, no marker writes. Exact create options and failure cleanup.
    module=sys.modules[__name__]
    for fail in (False,True):
        volume=NS(object_id='vo-fixture',with_mount_options=Mock())
        volume.with_mount_options.return_value=volume
        sb=NS(object_id='sb-fixture',poll=Mock(side_effect=[None,137]),
              mount_image=Mock(),filesystem=NS(copy_from_local=Mock()),terminate=Mock())
        sdk=NS(Sandbox=NS(create=Mock(return_value=sb),list=lambda:[]))
        def tx(*args):
            command=args[1]
            if command[0]=='sha256sum':
                raw=Path(__file__).with_name('modal_readonly_runtime_probe.py').read_bytes()
                return hashlib.sha256(raw).hexdigest()+'  '+command[1]
            if fail:raise ValueError('fixture failure')
            return 'READ_ONLY_RUNTIME_PROBE='+json.dumps(EXPECTED)
        with ExitStack() as stack:
            for key,value in {'stage_tools':Mock(),'text_exec':tx,'verify_idle':Mock(),
                              'spend':lambda *args:Decimal('1.93932453')}.items():
                stack.enter_context(patch.object(module,key,value))
            try:
                execute(sdk,object(),'app',volume,'root','snapshot',Decimal('1.93932453'),
                        Decimal('0.22267200'),monotonic()+240)
            except ValueError:
                if not fail:raise
            else:
                if fail:raise AssertionError('fixture failure accepted')
        sdk.Sandbox.create.assert_called_once_with('sleep','infinity',app='app',image='root',
            name=NAME,cpu=(8,8),memory=(65536,65536),runtime='vm',timeout=300,
            block_network=True,volumes={'/andarium-volume':volume},secrets=[])
        volume.with_mount_options.assert_called_once_with(read_only=True,sub_path='/')
        sb.terminate.assert_called_once_with(wait=True)
    print('READ_ONLY_PROBE_SINGLE_CREATE_CONFIG_AND_FAILURE_CLEANUP_PASS',flush=True)

if __name__=='__main__':
    import sys
    if sys.argv[1:]==['--selftest']:selftest()
    elif sys.argv[1:]==['--once']:main()
    else:raise SystemExit('explicit single-use command required')
