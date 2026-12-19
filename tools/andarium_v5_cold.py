"""One owner-approved December V5 build. No automatic retry or signing."""
from datetime import datetime, timezone
from decimal import Decimal as D, ROUND_CEILING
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
from andarium_v5_cycle import require, past_cost, PREVIOUS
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

PARENT = 'a0cb31dcdd1b1bcb8d9803d4d945e2a75fc7b66e'
VID = 'vo-qMUpcfTdKql3qArt9rksTX'
UNTIL = datetime(2026, 12, 19, 12, 55, tzinfo=timezone.utc)
# This is the residual authorization. Keep 10 cents for the difference
# between workspace and app meters plus 2 cents for rounding, apart from rate error.
LIMIT = D('12.82')
RUST_HIGH = D('10.46')
RUST_APP = D('10.19581066')
# Keep the full recorded workspace debit even if the workspace settles lower.
HIGH = D('10.02406564')
APP = D('9.97639172')
# Last dashboard balance less higher debit and a further three cents.
CREDIT_FLOOR = D('20.80') - D('.82') - D('.44') - D('.03')
CPU = 17
PRIOR_RUN = 'sb-01MA65TYJYSVX0NG2T1CHHK9K8'
HISTORY = PREVIOUS + (PRIOR_RUN,'sb-01MA68DADMKEDM621P3K6J81RV',
                      'sb-01MA6B3709CNCYD5RTRRBVN1N5','sb-01MA6E8ABPJR06W1END45NH7GX',
                      'sb-01MA6RGF69SYFEDR4RG643JDKW','sb-01MA6W8D4ZZFHWVJGHAYFWFN69',
                      'sb-01MA70518GN28F1C33D5P7RX2Z','sb-01MA7380VB77GH4R3AXSZDG23W')
EXPORT = '2cbdce050e8666a09b2cc87acc38e85badf30f150949d7c3bbcf7f1289dc0b30'
NAME = 'andarium-v5-a0cb31d-1001'
MIB = 1024**2


def fresh():
    now = datetime.now(timezone.utc)
    require(datetime(2026, 12, 19, 12, 24, tzinfo=timezone.utc) <= now < UNTIL, 'window')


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
    require(not subprocess.check_output(['git','status','--porcelain']), 'dirty checkout')
    compiler_bundle(HERE)
    require(hashlib.sha256((HERE/'modal_v5_export.py').read_bytes()).hexdigest() == EXPORT, 'export')
    fresh()


def capacity():
    # Use the larger detail reading 146.0 (aggregate 142.7), age 14 days.
    # Add a full display increment and a separate pending-write reserve.
    # Inputs travel inbound to disposable root. Only mounted Volume I/O for output.
    return capacity_screen(storage_used=156873680487, egress_used=10737419,
        outstanding_storage=CAP + 128*MIB, outstanding_egress=16*MIB,
        checkpoint_storage=CHECKPOINT_STORAGE, checkpoint_egress=CHECKPOINT_EGRESS)


def observe(w):
    return billing.validate_observation(billing.observation(w.billing.summary(cycle='2026-12')))


def limits(obs, rates):
    billing.validate_observation(obs)
    cpu, mem = billing.rates_per_second(rates)
    require(cpu == D('0.00003942') and mem == D('0.00000667'), 'rate change')
    rate = CPU*cpu + 64*mem
    gross, used, error = [billing.number(obs[k]) for k in ('gross','compute_upper','uncertainty')]
    deployed = billing.number(obs['resources']['Deployed Apps'])
    require(gross >= D('3.01932453') and
            RUST_APP <= deployed <= used <= RUST_HIGH and
            billing.number(obs['billed']) == 0 and
            abs(used + billing.number(obs['adjustments']['Credits'])) <= D('0.02'), 'credit mismatch')
    # Keep the old gross check even though free Volume usage is fully offset.
    # Allow for two more daily accruals and 390 seconds of pending compute.
    daily = max(D('0.09'), rates['volume_storage_gib_month_cost'])*150 / 28
    # The current hour may settle downward. Keep the entire observed peak
    # against both credit and gross limits for the lifetime of this job.
    gross += RUST_HIGH - deployed
    available = min(LIMIT-D('.12'), D(30)-gross-2*daily, CREDIT_FLOOR, D(30)-RUST_HIGH)-error
    seconds = min(12600, int(available / rate)-390)
    reserve = (seconds + 390)*rate + error
    require(9000 <= seconds <= 12600 and reserve + D('9.30') <= D(22) and reserve <= LIMIT and gross+2*daily+reserve <= 30
            and RUST_HIGH+reserve <= 30 and reserve <= CREDIT_FLOOR, 'uncovered exposure')
    return seconds, rate, reserve


def input_volume(modal):
    v = modal.Volume.from_name(VOLUME, environment_name='main',create_if_missing=False)
    v.hydrate()
    require(v.object_id == VID, 'volume')
    return v


def reconcile_media_hour(rows, before, cycle, workspace):
    # This single closed interval has a known one-unit difference at
    # eight decimal places. No tolerance is added to other intervals.
    charge = parts = gap = D(0)
    for row in rows:
        values = tuple(row.cost_by_resource.values())
        require(values and all(type(x) is D and x.is_finite() and 0 <= x <= 30
                               for x in (row.cost,)+values), 'invalid component')
        subtotal = sum(values,D(0))
        gap += abs(row.cost-subtotal)
        charge += row.cost
        parts += subtotal
    require(before == D('8.62749550') and cycle == workspace == D('9.20467035')
            and charge == cycle-before == D('0.57717485')
            and parts == D('0.57717486') and gap == parts-charge == D('0.00000001'),
            'unexpected closed-hour evidence')
    debit = max(parts,charge).quantize(D('.01'),rounding=ROUND_CEILING)
    require(debit == D('0.58') and D('14.66')-debit == D('14.08'), 'residual')
    return debit


def reconcile_rust_hour(rows, before, cycle, workspace, later):
    """Accept only the Dec 19 11:00 UTC readings or settlement to the app total."""
    charge = parts = gap = D(0)
    for row in rows:
        values = tuple(row.cost_by_resource.values())
        require(values and all(type(x) is D and x.is_finite() and 0 <= x <= 30
                               for x in (row.cost,)+values), 'invalid resource charge')
        subtotal = sum(values,D(0))
        gap += abs(row.cost-subtotal)
        charge += row.cost
        parts += subtotal
    require(before == D('9.20467035') and cycle == APP and
            charge == cycle-before == D('0.77172137') and parts == D('0.77172136') and
            gap == charge-parts == D('0.00000001'), 'hour changed')
    require(later == 0 and workspace in (APP,HIGH) and HIGH-cycle == D('0.04767392'),
            'unrecognized workspace delta')
    debit = max(charge,parts,HIGH-before,workspace-before).quantize(D('.01'),rounding=ROUND_CEILING)
    require(debit == D('.82') and D('14.08')-debit == D('13.26'),
            'campaign remainder')
    return debit


def check_rust_usage(app, start, closed, prior, upper):
    """Reconcile the sole 12:00 UTC builder to its previously observed peak."""
    from datetime import timedelta

    def read(since):
        cost = parts = gap = D(0)
        while since <= closed:
            # The final chunk includes the current hour with no partial end.
            final = since + timedelta(days=7) > closed
            args = {} if final else {'until': since + timedelta(days=7)}
            for row in app.sandboxes.stats(since=since, **args):
                values = tuple(row.cost_by_resource.values())
                require(values and all(type(v) is D and v.is_finite() and 0 <= v <= 30
                                       for v in (row.cost,)+values), 'unverified cost')
                subtotal = sum(values, D(0))
                gap += abs(row.cost-subtotal)
                parts += subtotal
                cost += row.cost
            if final:
                break
            since = args['until']
        return cost, parts, gap

    hour = read(closed)
    cycle = read(start)
    print('APP_HOUR', *hour, 'APP_CYCLE', *cycle, flush=True)
    require(hour == (D('0.21941894'), D('0.21941894'), D(0)) and
            cycle == (RUST_APP, D('10.19581065'), D('0.00000001')) and
            prior == APP and prior + hour[0] == cycle[0], 'unexpected app usage')
    require(RUST_APP <= upper <= RUST_HIGH, 'workspace outside recorded range')
    debit = max(hour[0], cycle[0]-prior, upper-HIGH, RUST_HIGH-HIGH)
    amount = debit.quantize(D('.01'), rounding=ROUND_CEILING)
    require(amount == D('.44') and D('13.26')-amount == LIMIT and
            D('22') - LIMIT + D('.12') == D('9.30'), 'campaign ceiling')
    return amount


def admit(modal):
    fresh()
    space = capacity()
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
    require(len(set(HISTORY)) == len(HISTORY) == 24, 'historical coverage')
    for ident in HISTORY:
        old = modal.Sandbox.from_id(ident)
        require(old.object_id == ident and type(old.poll()) is int, 'job unresolved')
    start = datetime(2026,12,1,tzinfo=timezone.utc)
    t = datetime(2026,12,19,3,tzinfo=timezone.utc)
    prior = past_cost(app,start,t)
    previous = past_cost(app,t,t.replace(hour=4))
    corrected = past_cost(app,t.replace(hour=4),t.replace(hour=5))
    ipc = past_cost(app,t.replace(hour=5),t.replace(hour=6))
    tags = past_cost(app,t.replace(hour=6),t.replace(hour=7))
    idle = past_cost(app,t.replace(hour=7),t.replace(hour=9))
    detached = past_cost(app,t.replace(hour=9),t.replace(hour=10))
    cost = past_cost(app,start,t.replace(hour=10))
    require(abs(prior-D('1.31')) < D('.01') and abs(previous-D('2.51')) < D('.01')
            and abs(prior+previous-D('3.82')) < D('.01')
            and D('2.94') < corrected <= D('2.95') and abs(prior+previous+corrected-D('6.76')) < D('.01')
            and D('.63') < ipc <= D('.64') and abs(prior+previous+corrected+ipc-D('7.39')) < D('.01')
            and D('.93') < tags <= D('.94') and idle == 0 and abs(cost-detached-D('8.33')) < D('.01')
            and D('.29') < detached <= D('.30') and abs(cost-D('8.625')) < D('.01')
            and abs(cost-prior-previous-corrected-ipc-tags-detached) < D('.01'), 'unreconciled windows')
    end = t.replace(hour=11)
    cycle = past_cost(app,start,end)
    reconcile_media_hour(app.sandboxes.stats(since=t.replace(hour=10),until=end),
                         cost,cycle,D('9.20467035'))
    closed = t.replace(hour=12)
    total = past_cost(app,start,closed)
    reconcile_rust_hour(app.sandboxes.stats(since=end,until=closed),cycle,total,HIGH,D(0))
    debit = check_rust_usage(app,start,closed,total,billing.number(initial['compute_upper']))
    print('VERIFIED_APP',RUST_APP,'HELD_WORKSPACE_MAX',RUST_HIGH,'DEBIT',debit,
          'REMAINING',LIMIT,'ZERO_BILLED',flush=True)
    v = input_volume(modal)
    root, image = modal.Image.from_id(ROOT_IMAGE), modal.Image.from_id(SNAPSHOT)
    require(root.object_id == ROOT_IMAGE and image.object_id == SNAPSHOT, 'image')
    mounts = single_volume_mount(v,expected_id=VID)
    require(observe(w) == initial and billing.rate_snapshot(w.billing.rates()) == rates
            and not list(modal.Sandbox.list()), 'unstable admission')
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
    baseline = billing.number(initial['compute_upper'])
    require(baseline <= RUST_HIGH, 'baseline')
    require(PREFIX=='andarium-v5-1001-a0cb31d','generation')
    start = monotonic()
    end = start+seconds-90
    stop, failed = threading.Event(), threading.Event()
    sb = None
    sid = None

    def check():
        current = observe(w)
        elapsed = max(0,int(monotonic()-start))
        compute = billing.number(current['compute_upper'])
        gross = billing.number(current['gross'])
        # A downward meter correction never increases the approved budget.
        delta = max(D(0),compute-RUST_APP)
        pending = max(0,seconds-elapsed)*rate + 390*rate + D('.02')
        require(compute >= RUST_APP and delta <= reserve and delta+pending+D('.12') <= LIMIT and
                abs(compute + billing.number(current['adjustments']['Credits'])) <= D('.02') and
                gross >= billing.number(initial['gross']) - (baseline-RUST_APP) and gross+pending <= 30 and
                delta+pending <= CREDIT_FLOOR and compute+pending <= 30 and billing.rate_snapshot(w.billing.rates()) == rates,
                'monitor refused')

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
        sb = modal.Sandbox.create('sleep','infinity',app=app,image=root,name=NAME,
                cpu=(CPU,CPU),memory=(65536,65536),runtime='vm',timeout=seconds,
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
        out = command(sb,['python3','-B','-u',target,str(min(12480,int(remaining(end))-30))],end,8192)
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
                if Path(frame.filename).name in ('andarium_v5_cold.py','andarium_v5_stage.py'):
                    print('STOP_FRAME',Path(frame.filename).name,frame.lineno)
            raise SystemExit('STOP_NO_RETRY '+type(exc).__name__) from None
    else:
        raise SystemExit(2)
