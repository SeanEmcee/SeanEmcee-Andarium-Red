"""New single-use, two-VM bounded recovery fixture, never compilation.

Existing image/snapshot only; no mounted Volume, network, secrets or new
images. Host relays a small fixture through the existing Volume API.
Actual owner evidence previously reviewed expires at 00:00 UTC.
"""
import base64
from datetime import datetime, timezone, timedelta
from decimal import Decimal
import hashlib
import importlib.metadata
import inspect
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic

import modal_checkpoint_stage as staging
from modal_existing_input_evidence import MANIFEST, MANIFEST_SHA, CAP, pins, read_bounded
from modal_restored_base_verify import git, verify_projects
from modal_qualification_admission import ROOT_IMAGE, owner_scope, rates_per_second, check_event, OWNER_EVIDENCE_UNTIL
from modal_qualification_budget import compute_ceiling
from modal_vm_qualification import SNAPSHOT, VOLUME, ATTEMPT, RESULT, inspect_provider, config
from modal_qualification_reconcile import SANDBOX_ID
from modal_checkpoint_transport import put_verified, digest

PREFIX = "andarium-recovery-tests/20261203-two-vm/"
FIXTURE_CAP = 128 * 1024
MAX_NEW_BYTES = 256 * 1024
RESERVE = Decimal("1")
# Prior one-shot maximum remains reserved even if billing is delayed.
PRIOR_RESERVE = Decimal("1")
GUEST_ROOT = "/tmp/andarium-recovery-fixture"
STAMP = 1700000000123456789


def budget(summary, rates):
    metered, billed = summary.metered_cost, summary.billed_cost
    if any(type(v) is not Decimal or not v.is_finite() for v in (metered, billed)):
        raise ValueError("invalid billing evidence")
    if metered < 0 or billed > 0 or metered + RESERVE + PRIOR_RESERVE > Decimal("30"):
        raise ValueError("insufficient included allowance or net cost")
    cpu, ram = rates_per_second(rates)
    both = 2 * compute_ceiling(cpu, ram)
    if both > RESERVE / 2:
        raise ValueError("two VM ceiling leaves inadequate ancillary reserve")
    return both


class FixtureStore:
    def __init__(self, volume):
        self.volume = volume
        self.written = 0

    def put_once(self, path, data):
        if path not in {PREFIX + n for n in ("attempt.json", "fixture.tar", "result.json")} or not isinstance(data, bytes) or not 0 < len(data) <= FIXTURE_CAP or self.written + len(data) > MAX_NEW_BYTES:
            raise ValueError("fixture write outside fixed reservation")
        self.written += len(data)
        with self.volume.batch_upload(force=False) as batch:
            batch.put_file(io.BytesIO(data), "/" + path)

    def read(self, path):
        if path not in {PREFIX+n for n in ("attempt.json","fixture.tar","result.json")}:
            raise ValueError("outside fixture prefix")
        return self.volume.read_file(path)


def current_guards(modal):
    # Require enough time remaining in the previously reviewed owner evidence
    # window for both maximum duration allocations and host work. The approved
    # dashboard evidence: Starter $30 included, spend limit $0, 1 TiB-month
    # storage allowance, sole volume 145.1 GiB, egress 0/1TiB, sole environment.
    now = datetime.now(timezone.utc)
    if now + timedelta(minutes=15) >= OWNER_EVIDENCE_UNTIL:
        raise ValueError("owner dashboard evidence expires too soon")
    workspace = modal.Workspace.from_context()
    workspace.hydrate()
    raw = subprocess.check_output(["modal","container","list","--env","main","--json"], text=True, timeout=30)
    owner_scope(now, workspace.name, json.loads(raw))
    app = inspect_provider(modal)
    ceiling = budget(workspace.billing.summary(), workspace.billing.rates())
    print("RECOVERY_TWO_VM_COMPUTE_CEILING_USD=" + str(ceiling), flush=True)
    print("RECOVERY_PRIOR_ATTEMPT_BUDGET_RESERVED; OWNER_SCOPE_AND_CURRENT_RATE_CHECK_PASS", flush=True)
    volume = modal.Volume.from_name(VOLUME, environment_name="main", create_if_missing=False)
    marker = json.loads(read_bounded(volume, ATTEMPT.lstrip("/"), 4096))
    if marker != {"root":ROOT_IMAGE,"source":SNAPSHOT,"timeout":300}:
        raise ValueError("prior marker changed")
    if modal.Sandbox.from_id(SANDBOX_ID).poll() is None:
        raise ValueError("prior VM still active")
    try:
        read_bounded(volume, RESULT.lstrip("/"), 4096)
    except FileNotFoundError:
        pass
    else:
        raise ValueError("prior qualification result unexpectedly present")
    root = modal.Image.from_id(ROOT_IMAGE)
    snapshot = modal.Image.from_id(SNAPSHOT)
    if root.object_id != ROOT_IMAGE or snapshot.object_id != SNAPSHOT:
        raise ValueError("image identity mismatch")
    manifest = read_bounded(volume, MANIFEST, CAP)
    pins(manifest)
    # The user has approved this tiny new prefix only. No full-tree copy,
    # new Volume, snapshot, or network transfer within either VM.
    print("RECOVERY_EXISTING_VOLUME_AND_MANIFEST_VERIFIED; NEW_WRITE_CAP_BYTES=" + str(MAX_NEW_BYTES), flush=True)
    return app, volume, root, snapshot, manifest


def guest1_source():
    # Reuse exact existing functions; no duplicate Git identity logic.
    return (
        "import base64,hashlib,json,os,platform,re,subprocess,sys,tarfile,tempfile,xml.etree.ElementTree as ET\n"
        "from pathlib import Path,PurePosixPath\n"
        "MANIFEST_SHA="+repr(MANIFEST_SHA)+"\n"
        "SAMPLE='8731e6760935ad5289fd64c37d28155a0fa289e3'\n"
        +inspect.getsource(pins)+"\n"+inspect.getsource(git)+"\n"+inspect.getsource(verify_projects)+"\n"
        +r"""
if platform.system() != 'Linux' or platform.machine() != 'x86_64':
    raise ValueError('wrong guest architecture')
root=Path('/work/aosp17')
if not (root/'.repo/manifest.xml').is_file():
    raise ValueError('snapshot repo manifest missing')
raw=sys.stdin.buffer.read(2097153)
if len(raw)>2097152:
    raise ValueError('manifest too large')
count=verify_projects(root,pins(raw))
if count!=1239:
    raise ValueError('incomplete base verification')
free=os.statvfs(root).f_bavail*os.statvfs(root).f_frsize
# This is a small verification fixture, not a full compilation admission.
# Preserve the original 300 GiB experimental fresh-storage floor.
if free<300*1024**3:
    raise ValueError('guest below existing experimental storage floor')
fixture=Path('/tmp/andarium-recovery-fixture')
fixture.mkdir(mode=0o700,exist_ok=False)
(fixture/'Case').write_bytes(os.urandom(16384))
(fixture/'case').write_bytes(b'lowercase')
(fixture/'Case').chmod(0o751)
os.utime(fixture/'Case',ns=(1700000000123456789,1700000000123456789))
os.link(fixture/'Case',fixture/'hard')
(fixture/'sym').symlink_to('Case')
archive=subprocess.check_output(['tar','--format=pax','-cf','-','-C','/tmp','andarium-recovery-fixture'],timeout=10)
if not 0<len(archive)<=131072:
    raise ValueError('fixture archive cap')
print(json.dumps({'count':count,'free_bytes':free,'archive':base64.b64encode(archive).decode(),
                  'file_sha256':hashlib.sha256((fixture/'Case').read_bytes()).hexdigest(),
                  'archive_sha256':hashlib.sha256(archive).hexdigest()}))
"""
    )


def guest2_source():
    # Import the same owning isolated extraction implementation. No activation
    # or execution of files from the archive.
    source = Path(staging.__file__).read_text()
    source = source.split("\nif __name__ == '__main__':",1)[0]
    return source + r"""
import hashlib
raw=sys.stdin.buffer.read(131073)
if not 0<len(raw)<=131072 or hashlib.sha256(raw).hexdigest()!=sys.argv[1]:
    raise ValueError('fixture transport digest mismatch')
def check(stage):
    p=stage/'andarium-recovery-fixture'
    f=p/'Case'
    if hashlib.sha256(f.read_bytes()).hexdigest()!=sys.argv[2] or (p/'case').read_bytes()!=b'lowercase':
        raise ValueError('fixture content mismatch')
    if f.stat().st_mtime_ns!=1700000000123456789 or f.stat().st_mode&0o777!=0o751:
        raise ValueError('fixture metadata mismatch')
    if not os.path.samefile(f,p/'hard') or (p/'sym').readlink()!=Path('Case'):
        raise ValueError('fixture links mismatch')
with tempfile.TemporaryDirectory() as t:
    archive=Path(t)/'fixture.tar'
    archive.write_bytes(raw)
    stage_archive(archive,t,roots={'andarium-recovery-fixture'},max_bytes=131072,max_entries=20,check=check)
print('RECOVERY_VM2_FIXTURE_CONTENT_AND_METADATA_PASS')
"""


def execute(sandbox, source, data, args=(), timeout=220, output_cap=256*1024):
    process = sandbox.exec("python3","-B","-c",source,*args,timeout=timeout)
    for offset in range(0,len(data),32768):
        process.stdin.write(data[offset:offset+32768])
        process.stdin.drain()
    process.stdin.write_eof()
    process.stdin.drain()
    chunks=[]; n=0
    for block in process.stdout:
        if not isinstance(block,str):
            raise ValueError("unexpected guest stdout")
        n+=len(block.encode())
        if n>output_cap:
            raise ValueError("guest response cap exceeded")
        chunks.append(block)
    status=process.wait()
    if status!=0:
        # Do not emit unbounded or private guest logs.
        print("RECOVERY_GUEST_EXEC_EXIT="+str(status),flush=True)
        raise ValueError("guest command failed")
    return "".join(chunks)


def run_vm(modal, app, root, snapshot, number, command):
    sb=None
    try:
        sb=modal.Sandbox.create("sleep","infinity",app=app,image=root,
                 name="andarium-recovery-20261203-vm"+str(number),**config())
        print("RECOVERY_VM"+str(number)+"_ID="+sb.object_id,flush=True)
        if number==1:
            sb.mount_image("/work/aosp17",snapshot)
        result=command(sb)
        return sb.object_id,result
    finally:
        if sb is not None:
            sb.terminate(wait=True)
            if sb.poll() is None:
                raise RuntimeError("termination not verified")
            print("RECOVERY_VM"+str(number)+"_TERMINATION_VERIFIED",flush=True)


def launch():
    import modal
    check_event(os.environ)
    if importlib.metadata.version("modal")!="1.6.4":
        raise ValueError("unreviewed SDK version")
    if "timeout" not in inspect.signature(modal.Sandbox.exec).parameters:
        raise ValueError("SDK exec timeout unsupported")
    from modal.io_streams import StreamWriter
    if not all(callable(getattr(StreamWriter,n,None)) for n in ("write","write_eof","drain")):
        raise ValueError("SDK stdin unsupported")
    app,volume,root,snapshot,manifest=current_guards(modal)
    store=FixtureStore(volume)
    marker=json.dumps({"scope":"two sequential small fixture VMs; no compilation",
                       "root":ROOT_IMAGE,"snapshot":SNAPSHOT,"max_vms":2,
                       "timeout_each":300,"max_credit_usd":"1","write_cap":MAX_NEW_BYTES,
                       "run":os.environ["GITHUB_RUN_ID"]},sort_keys=True).encode()
    put_verified(store,PREFIX+"attempt.json",marker)
    print("RECOVERY_NEW_ATTEMPT_CONSUMED",flush=True)
    first,raw=run_vm(modal,app,root,snapshot,1,lambda sb:execute(sb,guest1_source(),manifest))
    result=json.loads(raw)
    if result.get("count")!=1239 or type(result.get("free_bytes")) is not int or result["free_bytes"]<300*1024**3:
        raise ValueError("base verification receipt invalid")
    archive=base64.b64decode(result["archive"],validate=True)
    if not 0<len(archive)<=FIXTURE_CAP or digest(archive)!=result["archive_sha256"]:
        raise ValueError("fixture integrity mismatch")
    print("RECOVERY_VM1_ALL_1239_BASE_HEADS_PASS; FREE_BYTES="+str(result["free_bytes"]),flush=True)
    t=monotonic()
    put_verified(store,PREFIX+"fixture.tar",archive)
    print("RECOVERY_FIXTURE_PUBLISH_READBACK_SECONDS="+str(round(monotonic()-t,3)),flush=True)
    seal=result["archive_sha256"]; file_hash=result["file_sha256"]
    del archive,raw,result
    # Only after VM1 terminates, recheck the original budget and provider
    # inventory. Read solely from durable Volume, never original VM memory.
    app,volume,root,snapshot,_=current_guards(modal)
    t=monotonic()
    restored=read_bounded(volume,PREFIX+"fixture.tar",FIXTURE_CAP)
    if digest(restored)!=seal:
        raise ValueError("independent volume readback mismatch")
    print("RECOVERY_FIXTURE_RESTORE_READ_SECONDS="+str(round(monotonic()-t,3)),flush=True)
    second,receipt=run_vm(modal,app,root,snapshot,2,lambda sb:execute(sb,guest2_source(),restored,(seal,file_hash),timeout=60,output_cap=4096))
    if second==first or receipt.strip()!="RECOVERY_VM2_FIXTURE_CONTENT_AND_METADATA_PASS":
        raise ValueError("independent VM fixture verification failed")
    print(receipt.strip(),flush=True)
    # Recheck billing and absence of active containers before recording success.
    current_guards(modal)
    record=json.dumps({"vm1":first,"vm2":second,"base_heads":1239,
                       "fixture_sha256":seal,"small_fixture_only":True,
                       "full_resume_verified":False,"compile_admitted":False},sort_keys=True).encode()
    put_verified(store,PREFIX+"result.json",record)
    print("RECOVERY_TWO_VM_SMALL_FIXTURE_PASS; FULL_ANDROID_RECOVERY_UNVERIFIED; NO_COMPILE_ADMISSION",flush=True)


def selftest():
    from types import SimpleNamespace as N
    d=Decimal
    rates={"cpu_hour_cost_sandbox":d("0.141912"),"mem_gib_hour_cost_sandbox":d("0.024012")}
    assert budget(N(metered_cost=d("0"),billed_cost=d("0")),rates)==d("0.44534400")
    for metered,billed in ((d("28.01"),d("0")),(d("1"),d("0.01")),(d("NaN"),d("0"))):
        try: budget(N(metered_cost=metered,billed_cost=billed),rates)
        except ValueError: pass
        else: raise AssertionError("unsafe budget admitted")
    compile(guest1_source(),"<guest1>","exec")
    compile(guest2_source(),"<guest2>","exec")
    # Real local archive creation and guest2 validation, not a VM result.
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        p=Path(t)/"andarium-recovery-fixture";p.mkdir()
        (p/"Case").write_bytes(b"fixture")
        (p/"case").write_bytes(b"lowercase")
        (p/"Case").chmod(0o751)
        os.utime(p/"Case",ns=(STAMP,STAMP))
        os.link(p/"Case",p/"hard")
        (p/"sym").symlink_to("Case")
        raw=subprocess.check_output(["tar","--format=pax","-cf","-","-C",t,p.name])
        out=subprocess.check_output([sys.executable,"-B","-c",guest2_source(),digest(raw),digest(b"fixture")],input=raw,text=False)
        assert out.strip()==b"RECOVERY_VM2_FIXTURE_CONTENT_AND_METADATA_PASS"
    print("PASS: two-VM budget, guest syntax and actual local fixture restore; no provider calls")


if __name__=="__main__":
    if sys.argv[1:]==["--selftest"]:
        selftest()
    elif sys.argv[1:]==["--run"]:
        launch()
    else:
        raise SystemExit("unsupported command")
