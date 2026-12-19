"""Offline V5 compiler for an already admitted disposable guest only.

No provider client, credential, publication, allocation or budget release.
The outer controller owns the shorter absolute deadline, kill and cleanup.
Never use the previous compact-attempt entry point for compilation.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
from time import monotonic

import modal_isolated_prepare as prep
from modal_changed_layer import (attach, detach, hash_image, remaining, mounted,
                                 real_directory, nonoverlap, GIB)
from modal_offline_producer import derive_restored_verifier, check_repo_control, once, REL
from modal_offline_repo import Guard, build_tools_input
from modal_prepare_guest import BACKING, CANDIDATE, IMAGE, LOWER, SIZE, LFS, GIT

VENDOR = Path("android/lineage-24/build/build-aosp.sh")
VENDOR_SHA = "ae50320d6d87e3f2aa42945befe07daf38776b26613fa20ce92b92b8ce25893b"
ORIGINAL_SHA = "21ebecd726c3c7e37550fbeabfc63047e2d6fb2772956c5e72e45726ad7af70d"
SCRATCH = Path("/andarium-build")
ROOT = Path("/andarium-build-root")
PRODUCT = Path("/work/build-output")
TARGET = Path("andarium-red-userdebug/target/product/lineage_andarium/obj/"
              "PACKAGING/target_files_intermediates/lineage_andarium-target_files.zip")
MAX_SECONDS = 12000


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def pinned(path, digest):
    require(path.is_file() and path.resolve(strict=True) == path and not path.is_symlink(),
            "missing or redirected producer")
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == digest, "producer hash differs")
    return raw.decode("utf-8")


def derive(red, kernarium, guard):
    # The restored verifier authenticates the original commit, tree, tracked
    # state and blob, then enforces prepared, diagnostic, build 1001 only.
    checked = derive_restored_verifier(red, guard)
    checked = checked[:once(checked, '\necho "ORIGINAL_RESTORED_SOURCE_VERIFIERS_PASS; NO_COMPILATION"')]
    original = pinned(red / REL, ORIGINAL_SHA)
    vendor = kernarium / VENDOR
    pinned(vendor, VENDOR_SHA)
    require(os.access(vendor, os.X_OK), "vendor build script is not executable")
    guard.run(kernarium, 'bash', '-n', str(vendor))
    # Remove unreachable online initialization, overlay and sync branches.
    start = once(checked, '\nelse\n  # Non-idempotent overlay installation')
    stop = once(checked, 'python3 -B android/lineage-24/tools/verify-aosp-patches.py')
    require(start < stop, "verifier ordering")
    checked = checked[:start] + '\nfi\ncd "$kernarium"\n' + checked[stop:]
    # Use pristine build-aosp.sh directly. The small-runner host derivative
    # sets GOMAXPROCS(1) and a 6 GiB Go target, even on a large machine.
    tail = original[once(original, '\nvariant=user\n'):]
    start = once(tail, '# The original vendor producer runs additional')
    call = once(tail, '\n"$derived" ')
    done = once(tail, '\nrm -f -- "$derived"')
    after = once(tail, '# The reviewed Soong producer emits')
    require(start < call < done < after, "producer ordering")
    tail = (tail[:start] + '"$kernarium/' + VENDOR.as_posix() + '"' +
            tail[call + len('\n"$derived"'):done] + '\n\n' + tail[after:])
    # Under pipefail, grep -q can close a long listing before unzip exits.
    # Read through EOF, preserving failures from either process.
    old = "grep -Eq '^SYSTEM/(system/)?(xbin|bin)/su$'"
    once(tail, old)
    script = checked + tail.replace(old, old.replace('-Eq', '-E') + ' >/dev/null')
    for token in ('repo init', 'repo sync', 'integrate_andarium.py', 'apply-aosp-patches.sh'):
        require(token not in script, 'unexpected preparation command')
    for token in ('ANDARIUM_PREPARED_SOURCE_CHECKPOINT_MATCHED', 'verify-aosp-patches.py',
                  'verify-mesa-venus-source.py', 'verify-accessibility-source.py',
                  'assemble-image.sh', 'create_unsigned_proof.py', 'verify_red_android17_guest.py'):
        once(script, token)
    return script


def capacity(path):
    real_directory(path)
    s = os.statvfs(path)
    require(not s.f_flag & (os.ST_RDONLY | os.ST_NOEXEC) and
            s.f_bavail * s.f_frsize >= 300 * GIB, "insufficient executable scratch space")


def compile_inside(end):
    require(os.getpid() == 1 and os.geteuid() == 0 and
            0 < remaining(end) <= MAX_SECONDS, "isolated compiler required")
    devices = Path('/proc/net/dev').read_text().splitlines()[2:]
    require({x.split(':')[0].strip() for x in devices} == {'lo'},
            "network isolation missing")
    out = CANDIDATE / 'out'
    for path in (out, PRODUCT):
        capacity(path)
        require(mounted(path) and not any(path.iterdir()) and
                path.stat().st_dev != prep.COMPANIONS.stat().st_dev, "scratch isolation")
    require(out.stat().st_dev == PRODUCT.stat().st_dev, 'unexpected output volume')
    # Reuse the independent package state, manifest, kernel, LFS and
    # restored-source checks against the actual mounted candidate.
    prep.inside(min(1800, int(remaining(end))), LFS, GIT, verify=True)
    red, k = prep.COMPANIONS / 'producer', prep.COMPANIONS / 'Kernarium'
    kernel = prep.kernel_artifact_path(prep.COMPANIONS, installed=True)
    guard = Guard(min(1800, int(remaining(end))), LFS)
    code = check_repo_control(guard, CANDIDATE).parent
    script = derive(red, k, guard)
    with build_tools_input(guard, CANDIDATE, prep.PACK_INPUT / 'objects'):
        with tempfile.NamedTemporaryFile(mode='w', dir=red / 'scripts', suffix='.sh') as f:
            f.write(script)
            f.flush()
            guard.run(red, 'bash', '-n', f.name)
            env = guard.env | {'PATH': str(code) + os.pathsep + prep.ENV['PATH'],
                               'GOMAXPROCS': '32', 'GOMEMLIMIT': '32GiB'}
            subprocess.run(['bash', f.name, str(k), str(CANDIDATE), str(kernel),
                            str(PRODUCT / 'proof'), '1001', '--jobs', '32',
                            '--diagnostic-userdebug', '--use-prepared-source'],
                           cwd=red, env=env, stdin=subprocess.DEVNULL,
                           check=True, timeout=remaining(end))
    pinned(red / REL, ORIGINAL_SHA)
    pinned(k / VENDOR, VENDOR_SHA)
    remaining(end)


def child(end, deps, donor):
    require(os.getpid() == 1 and os.geteuid() == 0, 'namespace required')
    prep.verify_immutable_inputs(deps, donor, prep.PACK_INPUT)
    for src, target, ro in (
            (CANDIDATE, CANDIDATE, False), (BACKING / 'companions', prep.COMPANIONS, False),
            (deps, prep.DEPS, True), (donor, prep.DONOR, True), (prep.TOOLS, prep.TOOLS, True),
            (prep.PACK_INPUT, prep.PACK_INPUT, True),
            (SCRATCH / 'out', CANDIDATE / 'out', False),
            (SCRATCH / 'product', PRODUCT, False)):
        dst = ROOT / target.relative_to('/')
        prep.exact_mount(src, dst, end, readonly=ro)
        require(os.path.samefile(src, dst), 'bind identity differs')

    def mount(*args):
        subprocess.run(['mount', *args], check=True, timeout=remaining(end))

    mount('-t', 'proc', '-o', 'nosuid,nodev,noexec', 'proc', real_directory(ROOT / 'proc'))
    dev = real_directory(ROOT / 'dev')
    for name in ('null', 'zero', 'random', 'urandom'):
        (dev / name).touch(exist_ok=False)
        mount('--bind', '/dev/' + name, dev / name)
    for name, target in [('fd', '/proc/self/fd'), ('stdin', 'fd/0'),
                         ('stdout', 'fd/1'), ('stderr', 'fd/2')]:
        (dev / name).symlink_to(target)
    (dev / 'shm').mkdir(exist_ok=True)
    mount('-t', 'tmpfs', '-o', 'nosuid,nodev,size=256m,mode=1777', 'tmpfs', real_directory(dev / 'shm'))
    cmd = ['chroot', str(ROOT), '/usr/bin/setpriv',
           '--bounding-set=-sys_admin,-sys_chroot,-sys_ptrace,-sys_rawio,-mknod',
           '--no-new-privs', '/bin/bash', '-euc',
           'bash /andarium-tools/modal_offline_host.sh /inputs/host "$1"; '
           'exec python3 -B /andarium-tools/modal_v5_compile.py --inside',
           'andarium', prep.HOST_SEAL]
    os.execvpe(cmd[0], cmd, prep.ENV | {'ANDARIUM_PHASE_DEADLINE': repr(end)})


def compile_detached(ident, root_input, deps, donor, deadline):
    """Consume the private preparation layer, never a retained or writable volume.

    Reserve 120 seconds within the guest deadline for synchronous detach.
    The caller must terminate the whole VM on any failure or ambiguity.
    """
    require(os.geteuid() == 0 and os.uname().machine == 'x86_64' and
            Path(__file__).resolve() == prep.TOOLS / 'modal_v5_compile.py', 'guest layout')
    require(math.isfinite(deadline) and 120 < remaining(deadline) <= MAX_SECONDS, 'deadline')
    end = deadline - 120
    prep.identity(ident)
    require(ident.get('phase') == 'source-prepared' and ident['kernel_sha256'] == prep.KERNEL_SHA,
            'not the prepared source')
    prep.verify_immutable_inputs(root_input, deps, donor, LOWER, prep.PACK_INPUT)
    nonoverlap(ROOT, SCRATCH, root_input, deps, donor, prep.PACK_INPUT, LOWER,
               CANDIDATE, IMAGE.parent, BACKING, prep.TOOLS)
    require(hash_image(IMAGE, SIZE, end) == ident['prepared_source_sha256'], 'layer changed')
    SCRATCH.mkdir(mode=0o700)
    require(SCRATCH.stat().st_dev == Path('/').stat().st_dev and not mounted(SCRATCH),
            'scratch must be on disposable root')
    capacity(SCRATCH)
    for name in ('out', 'product'):
        (SCRATCH / name).mkdir(mode=0o700)
    prep.stage(root_input, ROOT, min(1800, int(remaining(end))), published_seal=prep.ROOT_SEAL)
    attach(LOWER, IMAGE, BACKING, CANDIDATE, SIZE, end, fresh=False)
    try:
        prep.check_prepared(CANDIDATE.parent, phase='source-prepared')
        # Restore checks the completed input receipt, not a second reservation
        # for importing the already materialized source into the 8 GiB layer.
        receipt = prep.read_bounded_file(BACKING / 'companions' / prep.RECEIPT, 4096)
        require(json.loads(receipt) == dict(schema=1, pins=prep.PINS,
                dependency_seal=prep.SEAL, root_seal=prep.ROOT_SEAL,
                kernel_archive_sha256=prep.KERNEL_SHA,
                host_package_state_sha256=ident['toolchain_sha256']), 'toolchain identity')
        prep.verify_immutable_inputs(root_input, LOWER, deps, donor, prep.PACK_INPUT)
        cmd = ['unshare', '--mount', '--net', '--pid', '--fork', '--kill-child=SIGKILL',
               '--propagation', 'private', sys.executable, '-B', __file__, '--child', str(deps), str(donor)]
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, start_new_session=True,
                             env=prep.ENV | {'ANDARIUM_PHASE_DEADLINE': repr(end)})
        try:
            require(p.wait(timeout=remaining(end)) == 0, 'compiler failed')
        finally:
            if p.poll() is None:
                os.killpg(p.pid, signal.SIGKILL)
                p.wait(timeout=remaining(deadline))
        remaining(end)
    finally:
        detach(BACKING, CANDIDATE, IMAGE, SIZE, deadline)
    target = SCRATCH / 'out' / TARGET
    proof = real_directory(SCRATCH / 'product/proof')
    require(target.resolve(strict=True) == target and target.is_file() and
            target.stat().st_size > 0, 'missing target-files')
    remaining(deadline)
    return target, proof


def build_from_retained(deadline):
    """One invocation in an externally admitted VM. No persistent writer.

    The caller stages the two recovered files on disposable root at
    /andarium-input-stage/objects/pack. A controller must independently
    reserve and authenticate output delivery before invoking this function.
    """
    import modal_prepare_guest as guest
    from modal_changed_layer import readonly_mount, run
    from modal_compact_topology import reject_nested
    from modal_offline_repo import verify_pack_input
    require(math.isfinite(deadline) and 0 < remaining(deadline) <= MAX_SECONDS and
            os.geteuid() == 0 and os.uname().machine == 'x86_64' and
            Path(__file__).resolve() == prep.TOOLS / 'modal_v5_compile.py', 'guest required')
    # This is local exclusion only. External single-use ownership is mandatory.
    Path('/andarium-v5-compiler-consumed').touch(mode=0o600, exist_ok=False)
    capacity(Path('/'))
    origin = real_directory(Path('/andarium-input-stage'))
    require(origin.stat().st_dev == Path('/').stat().st_dev and not mounted(origin) and
            {p.name for p in origin.iterdir()} == {'objects'}, 'unexpected input staging')
    reject_nested(origin)
    retained = readonly_mount(guest.RETAINED)
    reject_nested(guest.RETAINED)
    cutoff = min(deadline - 120, monotonic() + 240)
    remaining(cutoff)
    prep.PACK_INPUT.mkdir(mode=0o700)
    run(cutoff, 'mount', '--bind', str(origin), str(prep.PACK_INPUT))
    try:
        run(cutoff, 'mount', '-o', 'remount,bind,ro,nodev,nosuid', str(prep.PACK_INPUT))
        pack = readonly_mount(prep.PACK_INPUT)

        def check_views():
            require(readonly_mount(guest.RETAINED) == retained and
                    readonly_mount(prep.PACK_INPUT) == pack and
                    os.path.samefile(origin, prep.PACK_INPUT), 'input view changed')
            reject_nested(guest.RETAINED)
            reject_nested(prep.PACK_INPUT)

        check_views()
        verify_pack_input(Guard(int(remaining(cutoff)), 1), prep.PACK_INPUT / 'objects')
        guest.preflight_inputs(cutoff, guest.ROOT_INPUT, guest.DEPS,
                               guest.RETAINED / guest.MANIFEST, check_views)
        ident = prep.prepare_detached(guest.ROOT_INPUT, guest.HOSTROOT, LOWER, IMAGE, BACKING,
                                      CANDIDATE, guest.DEPS, guest.DONOR, SIZE,
                                      min(deadline - 120, monotonic() + 1800), LFS, GIT,
                                      companion_donor=guest.RETAINED)
        check_views()
        result = compile_detached(ident, guest.ROOT_INPUT, guest.DEPS, guest.DONOR, deadline - 60)
        check_views()
        return result
    finally:
        # No forced/lazy detach and no persistent writes on any failure.
        if mounted(LOWER) and not mounted(CANDIDATE) and not mounted(BACKING):
            run(deadline, 'umount', str(LOWER))
        run(deadline, 'umount', str(prep.PACK_INPUT))


if __name__ == '__main__':
    cutoff = float(os.environ['ANDARIUM_PHASE_DEADLINE'])
    require(math.isfinite(cutoff) and 0 < remaining(cutoff) <= MAX_SECONDS, 'invalid cutoff')
    if sys.argv[1:] == ['--inside']:
        compile_inside(cutoff)
    elif len(sys.argv) == 4 and sys.argv[1] == '--child':
        child(cutoff, Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        raise SystemExit('private compiler entry only')
