"""One-shot VM qualification; execution gated by the separate admission module."""
import hashlib
import inspect
import io
import json
import re
import sys
from decimal import Decimal
from modal_qualification_budget import check_compute_budget, TIMEOUT_SECONDS

SNAPSHOT = "im-01M83T5HTZS15J4ARK4DE1JYMA"
APP = "andarium-red-snapshot-validation"
VOLUME = "andarium-red-cache"
ATTEMPT = "/andarium-qualification/20261203-once/attempt.json"
RESULT = "/andarium-qualification/20261203-once/result.json"
MAX_BYTES = 4096
MIN_FREE_BYTES = 400_000_000_000
SAMPLE_SHA = "8731e6760935ad5289fd64c37d28155a0fa289e3"
VM_PROBE = r"""
import json, os, platform, subprocess, tempfile
from pathlib import Path
root = Path("/work/aosp17")
assert platform.system() == "Linux" and platform.machine() == "x86_64"
assert (root / ".repo/manifest.xml").is_file()
sha = subprocess.check_output(["git", "-C", str(root / "external/zlib"),
                               "rev-parse", "HEAD"], text=True, timeout=20).strip()
assert sha == "8731e6760935ad5289fd64c37d28155a0fa289e3"
free = os.statvfs(root).f_bavail * os.statvfs(root).f_frsize
mem = int(next(x.split()[1] for x in Path("/proc/meminfo").read_text().splitlines()
               if x.startswith("MemTotal:"))) * 1024
cpus = len(os.sched_getaffinity(0))
with tempfile.TemporaryDirectory(prefix=".qualification-", dir=root) as directory:
    p = Path(directory)
    (p / "Case").write_bytes(b"andarium")
    (p / "case").write_bytes(b"red")
    assert (p / "Case").read_bytes() == b"andarium"
    assert (p / "case").read_bytes() == b"red"
print(json.dumps({"arch":platform.machine(),"free_bytes":free,"mem_bytes":mem,
                  "logical_cpus":cpus,"sample_sha":sha,"case_sensitive_write":True}))
"""


def config():
    return dict(cpu=(8, 8), memory=(65536, 65536), timeout=TIMEOUT_SECONDS,
                runtime="vm", block_network=True, volumes={}, secrets=[])


def verify_probe(data):
    if (data.get("arch") != "x86_64" or data.get("sample_sha") != SAMPLE_SHA
            or data.get("case_sensitive_write") is not True):
        raise ValueError("snapshot sample or writable filesystem check failed")
    for key, limit in (("free_bytes", MIN_FREE_BYTES),
                       ("mem_bytes", 64 * 1024**3), ("logical_cpus", 16)):
        if type(data.get(key)) is not int or data[key] < limit:
            raise ValueError("capacity gate failed: " + key)


def put_once(volume, path, payload):
    if path not in (ATTEMPT, RESULT) or not 0 < len(payload) <= MAX_BYTES:
        raise ValueError("invalid qualification write")
    # No mount and no force: existing data must never be replaced.
    with volume.batch_upload(force=False) as batch:
        batch.put_file(io.BytesIO(payload), path)
    readback = b"".join(volume.read_file(path.lstrip("/")))
    if readback != payload:
        raise ValueError("durability readback mismatch")


def inspect_provider(modal):
    # Read-only SDK checks, never build an image or create an app.
    parameters = inspect.signature(modal.Sandbox.create).parameters
    needed = {"app", "image", "name", "runtime", "cpu", "memory", "timeout",
              "block_network", "volumes", "secrets"}
    if not needed.issubset(parameters):
        raise ValueError("SDK create signature incompatible")
    print("QUALIFICATION_CREATE_SIGNATURE_PASS")
    envs = list(modal.Environment.objects.list())
    if [e.name for e in envs] != ["main"]:
        raise ValueError("workspace environment scope changed")
    volumes = list(modal.Volume.objects.list(environment_name="main"))
    if [v.name for v in volumes] != [VOLUME]:
        raise ValueError("workspace volume scope changed")
    print("QUALIFICATION_SINGLE_ENVIRONMENT_VOLUME_PASS")
    active = list(modal.Sandbox.list())
    if active:
        raise ValueError("existing sandbox present; do not duplicate")
    app = modal.App.lookup(APP, create_if_missing=False)
    print("QUALIFICATION_EXISTING_APP_REACHABLE")
    rates = modal.Workspace.from_context().billing.rates()
    # Labels only, never account-specific prices. Future review binds
    # exact keys and units rather than assuming that any rate is a CPU rate.
    keys = sorted(str(k) for k in rates)
    if not keys or any(not re.fullmatch(r"[A-Za-z0-9_. /()-]{1,80}", k) for k in keys):
        raise ValueError("unexpected rate labels")
    print("QUALIFICATION_RATE_LABELS=" + json.dumps(keys))
    print("QUALIFICATION_READ_ONLY_INSPECTION_COMPLETE; NO_ALLOCATION")
    return app


def qualify_after_review(modal, *, root_id, cpu_rate, ram_rate,
                         eligible_remaining, reviewed_scope):
    """Caller must independently prove fresh reviewed
    rates, root image provenance, account limits and total storage headroom.
    Only a bounded single-use test, never the Android compiler.
    """
    if reviewed_scope != "verified-all-gates":
        raise ValueError("admission evidence missing")
    if root_id != "im-vLxIQm8xp7TDwbfF7rCtOd":
        raise ValueError("separate verified root image required")
    app = inspect_provider(modal)
    summary = modal.Workspace.from_context().billing.summary()
    ceiling, reserve = check_compute_budget(metered=summary.metered_cost, billed=summary.billed_cost,
                         eligible_remaining=eligible_remaining,
                         cpu_rate=cpu_rate, ram_rate=ram_rate)
    print("QUALIFICATION_COMPUTE_CEILING_USD=" + str(ceiling), flush=True)
    print("QUALIFICATION_RESERVE_USD=" + str(reserve), flush=True)
    root = modal.Image.from_id(root_id)
    snapshot = modal.Image.from_id(SNAPSHOT)
    if root.object_id != root_id or snapshot.object_id != SNAPSHOT:
        raise ValueError("image identity mismatch")
    volume = modal.Volume.from_name(VOLUME, environment_name="main", create_if_missing=False)
    # Consume authorization before launch; never overwrite this attempt or retry
    # a failed/ambiguous create. Retain this small record for reconciliation.
    marker = json.dumps({"root":root_id,"source":SNAPSHOT,"timeout":TIMEOUT_SECONDS}).encode()
    put_once(volume, ATTEMPT, marker)
    sandbox = None
    try:
        sandbox = modal.Sandbox.create("sleep", "infinity", app=app,
                name="andarium-qualification-20261203-once", image=root, **config())
        print("QUALIFICATION_SANDBOX_ID=" + sandbox.object_id, flush=True)
        sandbox.mount_image("/work/aosp17", snapshot)
        proc = sandbox.exec("python3", "-c", VM_PROBE, timeout=120)
        raw = proc.stdout.read()
        if proc.wait() != 0 or len(raw.encode()) > MAX_BYTES:
            raise ValueError("probe failed")
        data = json.loads(raw)
        print("QUALIFICATION_CAPACITY_OBSERVED=" + json.dumps(data, sort_keys=True), flush=True)
        verify_probe(data)
    finally:
        if sandbox is not None:
            sandbox.terminate(wait=True)
            if sandbox.poll() is None:
                raise RuntimeError("termination not verified")
            print("QUALIFICATION_TERMINATION_VERIFIED", flush=True)
    # Readback after termination proves only tiny host-published receipt
    # persistence, not a full source/out archive restore.
    payload = json.dumps({"sandbox_id":sandbox.object_id,"probe":data,
                          "sample_only":True,"full_resume_verified":False},
                         sort_keys=True).encode()
    put_once(volume, RESULT, payload)
    print("QUALIFICATION_RECEIPT_SHA256=" + hashlib.sha256(payload).hexdigest())
    print("QUALIFICATION_VM_PROBE_PASS; FULL_BUILD_RESUME_UNVERIFIED")


def selftest():
    c = config()
    assert c == dict(cpu=(8,8), memory=(65536,65536), timeout=300,
                     runtime="vm", block_network=True, volumes={}, secrets=[])
    compile(VM_PROBE, "<vm-probe>", "exec")
    good = dict(arch="x86_64", sample_sha=SAMPLE_SHA, case_sensitive_write=True,
                free_bytes=MIN_FREE_BYTES, mem_bytes=64*1024**3, logical_cpus=16)
    verify_probe(good)
    for bad in ({"arch":"aarch64"}, {"sample_sha":"wrong"},
                {"case_sensitive_write":False}, {"free_bytes":MIN_FREE_BYTES-1},
                {"mem_bytes":64*1024**3-1}, {"logical_cpus":15},
                {"free_bytes":True}):
        try:
            verify_probe(good | bad)
        except ValueError:
            pass
        else:
            raise AssertionError("invalid probe accepted")
    for path, payload in ((ATTEMPT,b""),(RESULT,b"x"*(MAX_BYTES+1)),("/wrong",b"x")):
        try:
            put_once(None,path,payload)
        except ValueError:
            pass
        else:
            raise AssertionError("invalid persistent write accepted")
    print("PASS: qualification config, probe rejection and bounded write rejection; no provider calls")


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        selftest()
    elif sys.argv[1:] == ["--inspect"]:
        import modal
        inspect_provider(modal)
    else:
        raise SystemExit("QUALIFICATION_EXECUTION_NOT_WIRED; no allocation")
