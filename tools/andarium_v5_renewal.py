"""Andarium V5 one-use controller for renewed credits. Inert without the reviewed push."""
from datetime import datetime, timezone
from decimal import Decimal as D
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
from time import monotonic
import traceback

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from andarium_v5_cycle import require
from andarium_v5_stage import compiler_bundle, stage_compiler
from andarium_v5_candidate import unpack
import modal_compact_credit_budget as billing
from modal_volume_inspection_contract import capacity_screen, CHECKPOINT_EGRESS, CHECKPOINT_STORAGE
from modal_compact_runtime import single_volume_mount
from modal_vm_qualification import inspect_provider, VOLUME
from modal_existing_input_evidence import SNAPSHOT
from modal_qualification_admission import ROOT_IMAGE
from modal_offline_repo import V5_FILES
from modal_v5_export import CAP, PREFIX
from modal_changed_layer import remaining

from andarium_v5_graph import HISTORY as PREVIOUS_WRITERS
from modal_v5_compile import MAX_SECONDS

HISTORY = PREVIOUS_WRITERS + ('sb-01MA7QPH66Q0FSD3E3YE4WDYC0',)
VID = 'vo-qMUpcfTdKql3qArt9rksTX'
CPU, MEMORY_GIB = 16, 64
SECONDS = 19800
LIMIT = D('22')
BILLING_CYCLE = '2027-01'
MIB = 1024**2
# No dashboard observation exists at review time. No launch by default.
PARENT = ''
EXPORT = ''
EVIDENCE = None


def review(evidence, now):
    require(type(evidence) is dict and set(evidence) == {
        'observed_utc', 'remaining', 'spend_limit', 'usage_limit', 'billed',
        'storage_upper_bytes', 'egress_upper_bytes', 'cycle', 'workspace'}, 'evidence')
    stamp = datetime.strptime(evidence['observed_utc'], '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)
    require(stamp.strftime('%Y-%m') == BILLING_CYCLE and now.strftime('%Y-%m') == BILLING_CYCLE
            and 0 <= (now-stamp).total_seconds() <= 1200 and now < datetime(2027,1,1,17,tzinfo=timezone.utc),
            'renewal, freshness or artifact lifetime')
    require(evidence['workspace']=='seanemcee' and evidence['cycle']==BILLING_CYCLE and
            billing.number(evidence['usage_limit'])==30 and billing.number(evidence['spend_limit'])==0
            and billing.number(evidence['billed'])==0 and LIMIT <= billing.number(evidence['remaining']) <= 30,
            'credit-only workspace required')
    return capacity_screen(storage_used=evidence['storage_upper_bytes'], egress_used=evidence['egress_upper_bytes'],
        outstanding_storage=CAP + 128*MIB, outstanding_egress=16*MIB,
        checkpoint_storage=CHECKPOINT_STORAGE, checkpoint_egress=CHECKPOINT_EGRESS)


def fresh():
    return review(EVIDENCE, datetime.now(timezone.utc))


def scope():
    env = os.environ
    require(env['GITHUB_REPOSITORY'] == 'SeanEmcee/SeanEmcee-Andarium-Red' and
            env['GITHUB_REF'] == 'refs/heads/build/andarium-v5-guest-20261218' and
            env['GITHUB_EVENT_NAME'] == 'push' and env['GITHUB_ACTOR_ID'] == '89365477' and
            env['GITHUB_RUN_ATTEMPT'] == '1' and env['MODAL_ENVIRONMENT'] == 'main', 'event')
    event = json.loads(Path(env['GITHUB_EVENT_PATH']).read_bytes())
    sha = env['GITHUB_SHA']
    require(event['before'] == PARENT and event['after'] == sha and event['forced'] is False and
            event['repository']['private'] is False and event['repository']['id'] == 1464535596 and
            event['ref'] == env['GITHUB_REF'], 'event identity')
    require(subprocess.check_output(['git','rev-list','--parents','-1','HEAD'],text=True).split()
            == [sha,PARENT], 'source identity')
    require(re.fullmatch('[0-9a-f]{40}', PARENT) and PREFIX == 'andarium-v5-1001-'+PARENT[:7], 'generation')
    require(not subprocess.check_output(['git','status','--porcelain']), 'dirty checkout')
    compiler_bundle(HERE)
    require(hashlib.sha256((HERE/'modal_v5_export.py').read_bytes()).hexdigest() == EXPORT, 'export')
    fresh()


def observe(w):
    require(datetime.now(timezone.utc).strftime('%Y-%m') == BILLING_CYCLE, 'wrong cycle')
    return billing.validate_observation(billing.observation(w.billing.summary(cycle=BILLING_CYCLE)))


def input_volume(modal):
    v = modal.Volume.from_name(VOLUME, environment_name='main',create_if_missing=False)
    v.hydrate()
    require(v.object_id == VID, 'volume')
    return v


def readings(obs):
    billing.validate_observation(obs)
    used = billing.number(obs['resources']['Deployed Apps'])
    credit = -billing.number(obs['adjustments']['Credits'])
    gross = billing.number(obs['gross'])
    require(abs(credit-used) <= D('.02') and billing.number(obs['billed']) == 0, 'credit offset')
    # The legacy compute_upper includes a December minimum even in a new cycle.
    # Retain that minimum for monthly caps, but charge the full observed new usage.
    return max(used,credit,gross-billing.number(obs['resources']['Volumes'])), gross


def limits(obs, rates):
    cpu,mem = billing.rates_per_second(billing.rate_snapshot(rates))
    require((cpu,mem)==(D('0.00003942'),D('0.00000667')), 'rate changed')
    rate = CPU*cpu + MEMORY_GIB*mem
    used,gross = readings(obs)
    require(used <= D('.01') and billing.number(obs['resources']['Deployed Apps'])==0,
            'renewed cycle already active')
    reserve = (SECONDS+390)*rate + D('.02')
    daily = max(D('0.09'),rates['volume_storage_gib_month_cost'])*150/28
    require(SECONDS-90-30-420 == MAX_SECONDS and reserve+D('.12') <= LIMIT and
            max(gross,billing.HISTORICAL_GROSS_FLOOR)+2*daily+reserve <= 30 and
            billing.number(obs['compute_upper'])+reserve <= 30, 'uncovered exposure')
    return SECONDS,rate,reserve


def monitor_cost(obs, rates, elapsed, reserve):
    used,gross = readings(obs)
    cpu,mem = billing.rates_per_second(rates)
    pending = (max(0,SECONDS-elapsed)+390)*(CPU*cpu+MEMORY_GIB*mem) + D('.02')
    require(used <= reserve and used+pending+D('.12') <= LIMIT and gross+pending <= 30 and
            billing.number(obs['compute_upper']) + pending <= 30, 'meter outside allowance')


def admit(modal):
    space = fresh()
    require(space['storage_unreserved_bytes'] > 0 and space['egress_unreserved_bytes'] > 0,
            'storage or egress')
    w = modal.Workspace.from_context()
    w.hydrate()
    require(w.name == 'seanemcee' and modal.__version__ == '1.6.4', 'workspace')
    initial = observe(w)
    rates = billing.rate_snapshot(w.billing.rates())
    print('LIVE_GROSS',initial['gross'],'DEPLOYED',initial['resources']['Deployed Apps'],
          'CREDITS_APPLIED',-billing.number(initial['adjustments']['Credits']),
          'UPPER',initial['compute_upper'],'ZERO_BILLED',flush=True)
    seconds, rate, reserve = limits(initial,rates)
    app = inspect_provider(modal)
    require(len(set(HISTORY)) == len(HISTORY) == 27, 'historical coverage')
    for ident in HISTORY:
        old = modal.Sandbox.from_id(ident)
        require(old.object_id == ident and type(old.poll()) is int, 'job unresolved')
    start = datetime(2027,1,1,tzinfo=timezone.utc)
    for row in app.sandboxes.stats(since=start):
        require(row.cost == 0 and all(x==0 for x in row.cost_by_resource.values()), 'untracked usage')
    previous = billing.validate_observation(billing.observation(w.billing.summary(cycle='2026-12')))
    require(billing.number(previous['billed'])==0, 'December charge')
    require(not list(modal.Sandbox.list()), 'concurrent work')
    v = input_volume(modal)
    root, image = modal.Image.from_id(ROOT_IMAGE), modal.Image.from_id(SNAPSHOT)
    require(root.object_id == ROOT_IMAGE and image.object_id == SNAPSHOT, 'image')
    mounts = single_volume_mount(v,expected_id=VID)
    final = observe(w)
    print('RECHECK_GROSS',final['gross'],'DEPLOYED',final['resources']['Deployed Apps'],
          'UPPER',final['compute_upper'],'ZERO_BILLED',flush=True)
    limits(final,rates)
    require(abs(billing.number(final['gross'])-billing.number(initial['gross']))<=D('.01'), 'meter instability')
    require(billing.rate_snapshot(w.billing.rates()) == rates, 'rate instability')
    require(not list(modal.Sandbox.list()), 'workspace occupied')
    print('ADMISSION_PASS INCLUDED_ONLY MAX_PROVIDER_SECONDS', seconds,
          'PENDING_INCLUSIVE_USD', reserve, 'PRIOR_TERMINATED', len(HISTORY), flush=True)
    fresh()
    return w,initial,rates,app,root,image,mounts,seconds,rate,reserve


def command(sb, args, end, cap=256):
    p = sb.exec(*args, timeout=int(remaining(end)))
    raw = ''
    for part in p.stdout:
        remaining(end)
        raw += part
        require(len(raw.encode()) <= cap, 'response bound')
    code = p.wait()
    if code != 0:
        print('GUEST_EXIT', code, flush=True)
        for line in raw.splitlines()[-50:]:
            if re.fullmatch(r'[A-Za-z0-9_ .]{1,116}',line):
                print('GUEST',line,flush=True)
        for part in p.stderr:
            remaining(end)
            for frame in re.findall(r'File ".*/(modal_[a-z_0-9]+\.py)", line (\d+)',part[:4096]):
                print('GUEST_FRAME', *frame)
        raise RuntimeError('guest failure')
    remaining(end)
    return raw


def collect(modal, seal):
    v = input_volume(modal)
    data = bytearray()
    for block in v.read_file(PREFIX+'/receipt.json'):
        require(len(data)+len(block) <= 2048,'receipt bound')
        data.extend(block)
    require(hashlib.sha256(data).hexdigest()==seal,'receipt changed')
    receipt = json.loads(data)
    require(set(receipt) in ({'proof.zip','disk_sha256','target_sha256'},
                {'proof.zip','disk_sha256','target_sha256','target-files.zip'}), 'receipt keys')
    total = 65536
    for name in ['proof.zip','target-files.zip']:
        if name not in receipt:
            continue
        size,digest = receipt[name]
        require(type(size) is int and 0 < size <= CAP-total,'output size')
        total += size
        h = hashlib.sha256()
        count = 0
        for block in v.read_file(PREFIX+'/'+name):
            count += len(block)
            require(count <= size,'read overrun')
            h.update(block)
        require(count==size and h.hexdigest()==digest,'remote hash')
        print('INDEPENDENT_VOLUME_READBACK_PASS',name,count,digest,flush=True)
    print('PROOF_RECEIPT_SHA256',seal,flush=True)


def execute(modal, tmp):
    scope()
    w,initial,rates,app,root,image,mounts,seconds,rate,reserve = admit(modal)
    name = 'andarium-v5-'+PARENT[:7]+'-1001'
    start = monotonic()
    end = start+seconds-90
    stop, failed = threading.Event(), threading.Event()
    sb = None
    sid = None

    def check():
        current = observe(w)
        elapsed = max(0,int(monotonic()-start))
        require(billing.rate_snapshot(w.billing.rates()) == rates, 'rate drift')
        monitor_cost(current,rates,elapsed,reserve)

    def monitor():
        while not stop.wait(120):
            try:
                check()
                require(sb.object_id == sid, 'identity drift')
                print('CREDIT_MONITOR_PASS',int(monotonic()-start),flush=True)
            except BaseException:
                failed.set()
                print('CREDIT_MONITOR_STOP',flush=True)
                if sb.object_id == sid:
                    sb.terminate(wait=True)
                return

    watcher = threading.Thread(target=monitor,daemon=True)
    try:
        fresh()
        print('ONE_CREATE_REQUEST', flush=True)
        sb = modal.Sandbox.create('sleep','infinity',app=app,image=root,name=name,
                cpu=(CPU,CPU),memory=(MEMORY_GIB*1024,MEMORY_GIB*1024),runtime='vm',timeout=seconds,
                block_network=True,volumes=mounts,secrets=[])
        sid = sb.object_id
        require(sid not in HISTORY and re.fullmatch('sb-[A-Za-z0-9]+',sid),'sandbox identity')
        print('BOUND_SANDBOX',sid,flush=True)
        watcher.start()
        sb.mount_image('/base-source',image)
        command(sb,['mkdir','-p','/andarium-tools','/andarium-input-stage/objects/pack'],end)
        stage_compiler(sb,tmp,end,command)
        export = HERE/'modal_v5_export.py'
        target = '/andarium-tools/'+export.name
        sb.filesystem.copy_from_local(export,target)
        require(command(sb,['sha256sum',target],end).split()==[EXPORT,target], 'export changed')
        print('SEALED_COMPILER_DELIVERED',flush=True)
        for name in sorted(V5_FILES):
            remaining(end)
            sb.filesystem.copy_from_local(tmp/'input/objects/pack'/name,
                                          '/andarium-input-stage/objects/pack/'+name)
        print('SOURCE_INPUT_DELIVERED', flush=True)
        require(not failed.is_set(),'observer stopped')
        check()
        out = command(sb,['env','ANDARIUM_DEDICATED_VM='+PREFIX,'python3','-B','-u',target,str(min(MAX_SECONDS+420,int(remaining(end))-30))],end,8192)
        seals = re.findall(r'^V5_RECEIPT ([0-9a-f]{64})$',out,re.M)
        require(len(seals)==1 and not failed.is_set(),'missing output')
        print('OUTPUT_COMMITTED',seals[0],flush=True)
    finally:
        stop.set()
        try:
            if sb is not None:
                require(sb.object_id==sid, 'termination identity')
                if sb.poll() is None:
                    sb.terminate(wait=True)
                require(type(sb.poll()) is int, 'termination unresolved')
                print('TERMINATED',sid,flush=True)
            if watcher.is_alive():
                watcher.join(timeout=30)
            require(not watcher.is_alive() and not list(modal.Sandbox.list()), 'workspace not idle')
        finally:
            check()
            print('RECONCILED_ZERO_BILLED_KEEP_PENDING_RESERVE', flush=True)
    require(not failed.is_set(), 'financial monitor failed')
    collect(modal,seals[0])
    check()


if __name__ == '__main__':
    work = Path(os.environ['RUNNER_TEMP'])
    if sys.argv[1:] == ['input']:
        compiler_bundle(HERE)
        unpack(work/'recorded.zip',work/'input')
        print('RETAINED_PACK_AUTHENTICATED')
    elif sys.argv[1:] == ['once']:
        sys.path.append(str(work/'observer'))
        import modal
        try:
            execute(modal,work)
        except Exception as exc:
            for frame in traceback.extract_tb(exc.__traceback__):
                if Path(frame.filename).name in ('andarium_v5_renewal.py','andarium_v5_stage.py'):
                    print('STOP_FRAME',Path(frame.filename).name,frame.lineno)
            raise SystemExit('STOP_NO_RETRY '+type(exc).__name__) from None
    else:
        raise SystemExit(2)
