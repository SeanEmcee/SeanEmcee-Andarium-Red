"""Offline-only restartable custody for the pinned local SDK fixture.
No provider adapter. One durable phase attempt; recovery never creates.
"""
import ctypes as C
import fcntl
import json
import math
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from decimal import Decimal as D

sys.path.insert(0, str(Path(__file__).resolve().parent))
from modal_sdk_custody_policy import (fixture, APP, APP_ID, ENV, ACTIVE, MANAGEMENT,
    UNCERTAINTY, READY_ALLOWANCE, read)
from modal_application_boundary import OfflineBoundary
from modal_namespace_observer import sample, delta
from modal_sdk_offline_qualification import readline
from modal_volume_inspection_contract import (PHASES, RECEIPT, INSPECTION,
    CHECKPOINT_STORAGE, CHECKPOINT_EGRESS, lifecycle_screen, capacity_screen, financial_screen)


def record(path, value):
    # Publish a fully written immutable record, not a partially written target.
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.pending-')
    try:
        with os.fdopen(fd, 'w') as f:
            json.dump(value, f, sort_keys=True); f.flush(); os.fsync(f.fileno())
        os.link(name, path)
        d = os.open(path.parent, os.O_DIRECTORY)
        try: os.fsync(d)
        finally: os.close(d)
    finally: os.unlink(name)


def boot():
    return Path('/proc/sys/kernel/random/boot_id').read_text().strip()


def contract():
    caps = dict.fromkeys(PHASES, 65536); caps['receipt'] = 4*RECEIPT
    lifecycle_screen({p:caps[p]+MANAGEMENT for p in PHASES}, receipt_bytes=RECEIPT,
                     receipt_allowances=4, retries=0)
    capacity_screen(storage_used=156873680487, egress_used=10737419, outstanding_storage=0,
                    outstanding_egress=0, checkpoint_storage=CHECKPOINT_STORAGE, checkpoint_egress=CHECKPOINT_EGRESS)
    financial_screen(gross=D('3.01932453'), compute_upper=D('1.17'), uncertainty=D('.02'), billed=D(0),
                     cpu_hour=D('.141912'), memory_gib_hour=D('.024012'), egress_gib=D('.09'), other_upper=D('.01'))
    return caps


def child(site, root, mode, phase, fd, owner):
    # Arm after unshare/exec and before the worker can accept any request.
    libc = C.CDLL(None, use_errno=True)
    if libc.prctl(1, signal.SIGKILL, 0, 0, 0) or os.getppid() != owner:
        raise RuntimeError('parent-death protection not established')
    fixture(site, root, mode, phase, fd)


def exchange(site, root, mode, phase, known, deadline, lock_fd, caps):
    # The immutable marker is consumed even if startup or measurement fails.
    if time.monotonic() >= deadline: raise TimeoutError('original phase deadline expired')
    intent = read(root/'intent.json')
    record(root/(phase+'-attempt.json'), {'intent':intent, 'known_id':known})
    a,b = socket.socketpair(); proc = None
    try:
        env = {'PATH':'/usr/bin:/bin:/usr/sbin','HOME':str(root),
               'MODAL_CONFIG_PATH':str(root/'absent.toml'),'LANG':'C',
               'MODAL_DISABLE_API_PROXY':'1','MODAL_SANDBOX_V2':'1'}
        cmd = ['/usr/bin/unshare','--user','--map-root-user','--net','--','/bin/sh','-c',
               '/usr/sbin/ip link set lo up && exec "$@"','offline-recovery',sys.executable,'-I','-B',
               str(Path(__file__).resolve()),'child',str(site),str(root),mode,phase,str(b.fileno()),str(os.getpid())]
        proc = subprocess.Popen(cmd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                start_new_session=True, close_fds=True, pass_fds=(b.fileno(),lock_fd))
        b.close()
        if readline(proc,min(deadline,time.monotonic()+5)) != 'READY': raise ValueError('worker not ready')
        before = sample(proc.pid)
        if before[1] != (0,0): raise ValueError('nonzero initial counters')
        boundary = OfflineBoundary(caps,seconds=45,cleanup_seconds=22,reconciliation_seconds=10)
        boundary.next_phase = PHASES.index(phase)
        # No renewed phase time after restart or process startup.
        boundary.end = boundary.work_end = boundary.termination_end = deadline
        report = json.loads(boundary.exchange(phase,json.dumps({'phase':phase,'name':intent['name'],'known_id':known}).encode(),a))
        if report['phase'] != phase: raise ValueError('receipt phase mismatch')
        measured = delta(before,sample(proc.pid,before[0]))
        if measured+UNCERTAINTY+READY_ALLOWANCE > MANAGEMENT: raise ValueError('management threshold exceeded')
        if time.monotonic() >= deadline: raise TimeoutError('original phase deadline expired')
        report['observed_plus_allowances'] = measured+UNCERTAINTY+READY_ALLOWANCE+boundary.report()['total']
        record(root/(phase+'-result.json'),report)
        return report
    finally:
        a.close(); b.close()
        if proc is not None:
            if proc.poll() is None: os.killpg(proc.pid,signal.SIGKILL)
            proc.wait(timeout=1); proc.stdout.close(); proc.stdin.close()


def journal_state(root, intent, caps):
    """Validate recorded phase lineage before trusting custody or measurements.

    These are local consistency checks, not authenticated provider evidence.
    An incomplete phase remains consumed; no retry is authorized by this scan.
    """
    known = None
    results = {}
    attempts = set()

    def valid_id(value):
        return type(value) is str and re.fullmatch('sb-[A-Za-z0-9]+', value) is not None

    def adopt(value):
        nonlocal known
        if not valid_id(value) or (known is not None and known != value):
            raise ValueError('resource identity drift')
        known = value

    for phase in ACTIVE:
        attempt = root/(phase+'-attempt.json')
        result = root/(phase+'-result.json')
        if attempt.exists():
            if read(attempt) != {'intent':intent, 'known_id':known}:
                raise ValueError('phase attempt identity drift')
            attempts.add(phase)
        elif result.exists():
            raise ValueError('receipt lacks attempt')
        if phase == 'termination' and (root/'cleanup-id.json').exists():
            if phase not in attempts:
                raise ValueError('cleanup identity lacks consumed termination')
            custody = read(root/'cleanup-id.json')
            if type(custody) is not dict or set(custody) != {'id','name'} or custody['name'] != intent['name']:
                raise ValueError('cleanup identity drift')
            adopt(custody['id'])
        if not result.exists():
            continue
        r = read(result)
        if (type(r) is not dict or set(r) != {'phase','id','terminal','error','trace','observed_plus_allowances'}
            or r['phase'] != phase or type(r['terminal']) is not bool or type(r['trace']) is not list
            or (r['error'] is not None and (type(r['error']) is not str or not r['error']))
            or (r['id'] is not None and not valid_id(r['id']))
            or (r['error'] is None and r['id'] is None)
            or (r['terminal'] and (r['error'] is not None or phase == 'create_readiness'))):
            raise ValueError('invalid phase receipt')
        n = r['observed_plus_allowances']
        if type(n) is not int or not UNCERTAINTY+READY_ALLOWANCE <= n <= MANAGEMENT+caps[phase]:
            raise ValueError('invalid phase measurement')
        if r['id'] is not None and known is not None and r['id'] != known:
            raise ValueError('receipt resource identity drift')
        if r['error'] is None:
            if phase == 'termination' and not (root/'cleanup-id.json').exists():
                raise ValueError('termination receipt lacks persisted custody')
            adopt(r['id'])
        results[phase] = r
    if sum(r['observed_plus_allowances'] for r in results.values()) > INSPECTION:
        raise ValueError('combined observed reservation exceeded')
    return known, results, attempts


def recover(site, root, mode, lock_fd, caps, plan):
    intent = read(root/'intent.json')
    if (set(intent) != {'name','app','app_id','environment'} or intent['app'] != APP or
        intent['app_id'] != APP_ID or intent['environment'] != ENV or
        not re.fullmatch('offline-[0-9a-f]{32}',intent['name']) or
        plan['intent'] != intent or plan['mode'] != mode or plan['boot'] != boot()):
        raise ValueError('custody or boot identity mismatch')
    if not (root/'create_readiness-attempt.json').is_file(): raise ValueError('no creation intent consumed')
    if read(root/'create_readiness-attempt.json') != {'intent':intent,'known_id':None}:
        raise ValueError('creation attempt identity drift')
    deadlines = [plan[k] for k in ('work_end','termination_end','end')]
    if (set(plan) != {'intent','mode','boot','work_end','termination_end','end'} or
        any(type(v) not in (float,int) or not math.isfinite(v) for v in deadlines) or
        deadlines[1]-deadlines[0] != 12 or deadlines[2]-deadlines[1] != 10 or
        deadlines[2] > time.monotonic()+45):
        raise ValueError('original deadline partition differs')
    known, results, attempts = journal_state(root,intent,caps)
    errors = [read(root/'creation-error.json')['error']] if (root/'creation-error.json').exists() else []
    for phase,key in (('termination','termination_end'),('reconciliation','end')):
        # Never move backwards after reconciliation has been consumed, even
        # when termination expired or failed before its marker was published.
        if phase in attempts or (phase == 'termination' and 'reconciliation' in attempts):
            continue
        try:
            exchange(site,root,mode,phase,known,plan[key],lock_fd,caps)
        except Exception as exc: errors.append(type(exc).__name__+': '+str(exc))
        # Validate newly published records before using them for another phase.
        known, results, attempts = journal_state(root,intent,caps)
    terminal = results.get('reconciliation',{})
    complete = len(results)==3
    return {'fixture_terminal_evidence':bool(known and terminal.get('id')==known and terminal.get('terminal') and not terminal.get('error')),
            'measurement_complete_for_exercised_phases':complete,'known_observed_plus_allowances':sum(r['observed_plus_allowances'] for r in results.values()),
            'reservation':INSPECTION,'errors':errors,'live_admitted':False,'remote_cleanup_verified':False,'full_lifecycle_qualified':False}


def run(site, root, mode, resume=False):
    if mode not in ('success','lost','missing','foreign','crash'): raise ValueError('unknown fixture mode')
    caps = contract()
    if not resume: root.mkdir(mode=0o700)
    # The same open-file-description lock is inherited by the SDK child.
    # A second owner cannot enter while a surviving child holds it.
    fd = os.open(root/'owner.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if not resume:
            now = time.monotonic()
            intent = {'name':'offline-'+uuid.uuid4().hex,'app':APP,'app_id':APP_ID,'environment':ENV}
            record(root/'intent.json',intent)
            record(root/'plan.json',{'intent':intent,'mode':mode,'boot':boot(),'work_end':now+23,'termination_end':now+35,'end':now+45})
        plan = read(root/'plan.json')
        if not resume:
            try: exchange(site,root,mode,ACTIVE[0],None,plan['work_end'],fd,caps)
            except Exception as exc:
                record(root/'creation-error.json',{'error':type(exc).__name__+': '+str(exc)})
        return recover(site,root,mode,fd,caps,plan)
    finally: os.close(fd)  # do not explicitly unlock an inherited description


if __name__ == '__main__':
    if sys.argv[1]=='child': child(Path(sys.argv[2]),Path(sys.argv[3]),sys.argv[4],sys.argv[5],int(sys.argv[6]),int(sys.argv[7]))
    else: print(json.dumps(run(Path(sys.argv[2]).resolve(),Path(sys.argv[3]).resolve(),sys.argv[4],resume=sys.argv[1]=='recover'),sort_keys=True))
