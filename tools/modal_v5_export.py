"""Run the sealed compiler with a read-only source view and exclusive, capped output."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from time import monotonic
import zipfile

from modal_changed_layer import run, remaining, readonly_mount, real_directory
from modal_compact_topology import mount_identity, reject_nested
from modal_v5_compile import (build_from_retained, require, SCRATCH, probe_network, MAX_SECONDS,
                              FallbackTunnelError)
from modal_prepare_guest import RETAINED

VOLUME = Path('/andarium-volume')
CAP = 1536 * 1024**2
MEMBERS = ('release-manifest.json', 'guest/system.img', 'boot/kernel-command-line.txt',
           'guest/partition-layout.json')
PREFIX = 'andarium-v5-1001-c35d4a0'
CHUNK = 1024**2


def hash_file(path, end):
    require(path.resolve(strict=True) == path and path.is_file() and path.stat().st_size > 0,
            'unexpected output type')
    digest = hashlib.sha256()
    with path.open('rb') as f:
        while part := f.read(CHUNK):
            remaining(end)
            digest.update(part)
    return digest.hexdigest()


def package(proof, end):
    # Guest proof only. Archive creation and all readback occur before publication.
    archive = SCRATCH / 'proof.zip'
    with zipfile.ZipFile(archive, 'x', zipfile.ZIP_DEFLATED, compresslevel=5) as z:
        for name in MEMBERS:
            path = proof / name
            require(path.resolve(strict=True) == path and path.is_file() and path.stat().st_size,
                    'invalid proof member')
            remaining(end)
            z.write(path, name)
    with zipfile.ZipFile(archive) as z:
        require(tuple(z.namelist()) == MEMBERS, 'proof membership')
        for name in MEMBERS:
            h = hashlib.sha256()
            with z.open(name) as f:
                while data := f.read(CHUNK):
                    remaining(end)
                    h.update(data)
            require(h.hexdigest() == hash_file(proof / name, end), 'proof archive mismatch')
    return archive


def export(target, proof, end, check):
    generation = VOLUME / PREFIX
    archive = package(proof, end)
    required = archive.stat().st_size
    print('PROOF_BYTES', required, 'TARGET_BYTES', target.stat().st_size, flush=True)
    files = {'proof.zip': archive}
    if required + target.stat().st_size + 65536 <= CAP:
        files['target-files.zip'] = target
    require(required + 65536 <= CAP, 'proof exceeds storage')
    receipt = {name: [p.stat().st_size, hash_file(p, end)] for name, p in files.items()}
    receipt['target_sha256'] = hash_file(target, end)
    receipt['disk_sha256'] = hash_file(proof / 'guest/system.img', end)
    raw = json.dumps(receipt, sort_keys=True, separators=(',', ':')).encode()
    require(len(raw) < 2048, 'receipt size')
    check()
    generation.mkdir(mode=0o700, exist_ok=False)
    real_directory(generation)
    for name, path in files.items():
        size, digest = receipt[name]
        with path.open('rb') as src, (generation / name).open('xb') as dst:
            count = 0
            while data := src.read(CHUNK):
                remaining(end)
                count += len(data)
                require(count <= size and dst.write(data) == len(data), 'write length')
            require(count == size, 'short file')
        require(hash_file(generation / name, end) == digest, 'persistent readback')
    check()
    with (generation / 'receipt.json').open('xb') as f:
        require(f.write(raw) == len(raw), 'short receipt')
    run(end, 'sync', str(VOLUME))
    check()
    print('V5_RECEIPT', hashlib.sha256(raw).hexdigest(), flush=True)


@contextmanager
def private_vm_network(end):
    """Only the outer controller in the disposable, network-blocked VM may opt in.

    This switch is VM-wide. It affects creation of fallback tunnels in future
    namespaces. No interface in any existing namespace is modified. The normal
    compiler probes a fresh namespace again and never accepts a tunnel.
    """
    try:
        probe_network(end)
    except FallbackTunnelError:
        pass
    else:
        yield
        return

    require(os.environ.get('ANDARIUM_DEDICATED_VM') == PREFIX and os.geteuid() == 0 and
            Path(__file__).resolve() == Path('/andarium-tools/modal_v5_export.py') and
            os.path.samefile('/proc/self/ns/net', '/proc/1/ns/net'), 'dedicated VM required')
    control = Path('/proc/sys/net/core/fb_tunnels_only_for_init_net')
    require(control.resolve(strict=True) == control and control.read_text() == '0\n',
            'unsupported VM tunnel policy')
    try:
        require(control.write_text('1\n') == 2 and control.read_text() == '1\n',
                'VM tunnel policy failed')
        print('V5_TUNNELS_INIT_ONLY', flush=True)
        yield
    finally:
        require(control.write_text('0\n') == 2 and control.read_text() == '0\n',
                'VM tunnel policy restore failed')
        print('V5_TUNNELS_RESTORED', flush=True)


def main(seconds):
    require(600 <= seconds <= MAX_SECONDS + 420 and os.geteuid() == 0, 'external deadline')
    end = monotonic() + seconds
    original = mount_identity(VOLUME, readonly=False, provider_root=True)

    def check():
        remaining(end)
        require(mount_identity(VOLUME, readonly=False, provider_root=True) == original,
                'volume changed')
        reject_nested(VOLUME)

    check()
    require(not os.path.lexists(VOLUME / PREFIX), 'generation exists')
    # No root or donor writes during preparation or compilation.
    RETAINED.mkdir(mode=0o700, exist_ok=False)
    run(end, 'mount', '--bind', str(VOLUME), str(RETAINED))
    try:
        run(end, 'mount', '-o', 'remount,bind,ro,nodev,nosuid', str(RETAINED))
        view = readonly_mount(RETAINED)
        require(os.path.samefile(RETAINED, VOLUME), 'input identity')
        check()
        print('READONLY_SOURCE_VIEW_PASS', flush=True)
        cutoff = min(monotonic() + MAX_SECONDS, end - 420)
        with private_vm_network(cutoff):
            target, proof = build_from_retained(cutoff)
        require(readonly_mount(RETAINED) == view, 'source changed')
    finally:
        run(end, 'umount', str(RETAINED))
    export(target, proof, end, check)


def compiler_event(s):
    """Fixed labels and bounded numeric measurements only, never compiler text."""
    if s == 'FAILED: out/andarium-red-userdebug/soong/build.lineage_andarium.ninja':
        return 'V5_SOONG_GRAPH_FAILED'
    if re.fullmatch(r'V5_COMPILER_RESOURCES CHILD_MAXRSS_KIB [0-9]{1,12} VM_OOM_KILLS (?:UNKNOWN|[0-9]{1,10})', s):
        return s
    if s == 'ANDARIUM_SOONG_RUNTIME_LIMIT_ACTIVE: GoLimit=32GiB GOGC=20 GOMAXPROCS=21':
        return 'V5_SOONG_RUNTIME_ACTIVE'
    if m := re.fullmatch(r'ANDARIUM_SOONG_GO_STATS heapAllocMiB=([0-9]{1,7}) heapSysMiB=[0-9]{1,7} '
                         r'sysMiB=([0-9]{1,7}) totalAllocMiB=[0-9]{1,13} numGC=([0-9]{1,10}) '
                         r'goroutines=[0-9]{1,10}', s):
        return 'V5_SOONG_ALLOC_MIB %s SYS_MIB %s COLLECTIONS %s' % m.groups()
    if s == 'Killed' or 'signal: killed' in s or 'Killed process ' in s:
        return 'V5_COMPILER_KILLED'
    if 'out of memory' in s.lower() or 'cannot allocate memory' in s.lower():
        return 'V5_COMPILER_MEMORY_ERROR'
    if 'too many open files' in s.lower():
        return 'V5_COMPILER_FILE_LIMIT'
    if 'no space left on device' in s.lower():
        return 'V5_COMPILER_DISK_FULL'
    if 'permission denied' in s.lower() or 'operation not permitted' in s.lower():
        return 'V5_COMPILER_PERMISSION'
    if s.startswith(('panic:', 'fatal error:')):
        return 'V5_COMPILER_RUNTIME_ERROR'
    if 'depends on undefined module' in s or 'missing dependencies' in s:
        return 'V5_COMPILER_MISSING_DEPENDENCY'
    if s.startswith('error: ') and 'Android.bp:' in s:
        return 'V5_COMPILER_BLUEPRINT_ERROR'
    return None


def remember_failure(events, line):
    # Send only exact labels. Keep timeout and exit evidence even when a
    # traceback or the controller's last-50-lines filter would bury it.
    if line in ('V5_CUTOFF BUILD_TIMEOUT', 'V5_CUTOFF BUILD_SIGNAL', 'V5_CUTOFF BUILD_EXIT',
                'V5_CUTOFF PARENT_TIMEOUT', 'V5_CUTOFF CHILD_SIGNAL', 'V5_CUTOFF CHILD_EXIT'):
        events[line] = line
    elif line.startswith('subprocess.TimeoutExpired:'):
        events['timeout'] = 'V5_SUBPROCESS_TIMEOUT'
    elif line.startswith('subprocess.CalledProcessError:'):
        events['nonzero'] = 'V5_SUBPROCESS_NONZERO'


def summary(events, diagnostics, failures, failed):
    # Preserve the existing success path and never synthesize a receipt.
    tail = list(failures.values()) if failed else []
    return events[-(50 - len(tail)):] + diagnostics + tail


if __name__ == '__main__':
    # Keep private build output on temporary root only. Return phase markers and
    # source line numbers, never arbitrary filenames, contents or environment.
    log = Path('/andarium-v5-compiler.log')
    if len(sys.argv) == 3 and sys.argv[1] == '--private':
        main(int(sys.argv[2]))
    elif len(sys.argv) == 2:
        timeout = int(sys.argv[1])
        require(600 <= timeout <= MAX_SECONDS + 420, 'deadline')
        with log.open('xb') as out:
            result = subprocess.run([sys.executable, '-B', '-u', __file__, '--private', str(timeout)],
                                    stdout=out, stderr=subprocess.STDOUT, timeout=timeout)
        events = []
        diagnostics = []
        failures = {}
        compiling = False
        with log.open('rb') as stream:
            for line in stream:
                s = line[:512].decode('utf-8', 'replace').strip()
                if s == 'V5_COMPILER_STARTED':
                    compiling = True
                remember_failure(failures, s)
                if compiling and (event := compiler_event(s)):
                    events.append(event)
                if re.fullmatch(r'V5_NETWORK (?:PROBE|CHILD|INSIDE) (?:PASS|INVENTORY|NO_LOOPBACK|ROUTE|FALLBACK|EXTRA) [0-9]{1,5}',s):
                    if len(diagnostics)<16:
                        diagnostics.append(s)
                elif re.fullmatch(r'V5_COMMIT_READ (?:TIMEOUT|EXIT|OSERROR) [0-9a-f]{64}',s):
                    if len(diagnostics)<16:
                        diagnostics.append(s)
                elif re.fullmatch(r'V5_LFS_(?:PROJECT|PATH|OID) [0-9a-f]{64}|V5_LFS_INPUT (?:MEDIA|WORKTREE) [0-9]{1,11} (?:[0-9]{1,20}|ABSENT|NONFILE|UNKNOWN)',s):
                    if len(diagnostics)<16:
                        diagnostics.append(s)
                elif re.fullmatch(r'V5_REPO_TAG_COUNTS [0-9]{1,3} [0-9]{1,3}',s):
                    if len(diagnostics)<16:
                        diagnostics.append(s)
                elif re.fullmatch(r'V5_GIT_MARKER [0-9a-f]{64} [A-Z_]{1,24}|V5_INHERITED_LOCKS_ISOLATED [12]',s):
                    if len(diagnostics)<16:
                        diagnostics.append(s)
                elif re.fullmatch(r'V5_HEAD_REJECTED [0-9a-f]{64}|V5_DETACHED_HEADS_(?:VERIFIED|PRESERVED) 1239',s):
                    if len(diagnostics)<16:
                        diagnostics.append(s)
                elif re.fullmatch(r'V5_REPO_SYNC_EXIT -?[0-9]{1,3}',s):
                    if len(diagnostics) >= 16:
                        continue
                    diagnostics.append(s.replace(' -',' SIGNAL ') if ' -' in s else s)
                elif re.fullmatch(r'V5_DIRTY [0-9a-f]{64}(?: [0-9]{1,7}){5}|V5_PROJECT_CHECKOUT_VERIFIED 7201 1220807570 MISSING [0-9]{1,4}|V5_PROJECT_CHECKOUT_PRESENT',s):
                    if len(diagnostics) < 16:
                        diagnostics.append(s)
                elif re.fullmatch(r'V5_RECEIPT [a-f0-9]{64}|PROOF_BYTES \d+ TARGET_BYTES \d+', s):
                    events.append(s)
                elif re.match(r'^(READONLY_SOURCE|GUEST_|V5_PROJECT|V5_TUNNELS_|V5_COMPILER|V5_REPO_|V5_DETACHED_|ACTUAL_|QUALIFIED_|ORIGINAL_|ISOLATED_|OFFLINE_|BOUNDED_|ANDARIUM_|COMPILED_RED_)', s):
                    events.append(re.match('[A-Z_0-9]+', s)[0][:90])
                elif 'ManifestInvalidRevisionError' in s:
                    events.append('REPO_INVALID_REVISION')
                elif 'Cannot checkout ' in s:
                    events.append('REPO_CHECKOUT_FAILED')
                    match = re.search(r'Cannot checkout ([A-Za-z0-9_./+-]{1,256})(?=[: ]|$)',s)
                    if match and len(diagnostics)<16:
                        diagnostics.append('REPO_NAME_SHA256 '+hashlib.sha256(match[1].encode()).hexdigest())
                elif re.search(r'index\.lock|HEAD\.lock|cannot lock ref',s):
                    events.append('GIT_LOCK_ERROR')
                elif 'post-checkout' in s:
                    events.append('GIT_POST_CHECKOUT_ERROR')
                elif 'Read-only file system' in s:
                    events.append('GIT_READ_ONLY_FILESYSTEM')
                elif 'No space left on device' in s:
                    events.append('GIT_STORAGE_EXHAUSTED')
                elif 'unable to write' in s or 'unable to create file' in s:
                    events.append('GIT_WRITE_FAILED')
                elif 'would be overwritten' in s:
                    events.append('GIT_LOCAL_CONFLICT')
                elif 'smudge filter' in s or 'filter-process' in s:
                    events.append('GIT_FILTER_FAILURE')
                elif 'unable to create thread' in s or "can't start new thread" in s:
                    events.append('REPO_THREAD_FAILED')
                elif 'unable to access' in s or 'transport' in s and 'not allowed' in s:
                    events.append('REPO_ACCESS_FAILED')
                elif m := re.match(r'File ".*/(modal_[a-z0-9_]+\.py)", line (\d+)', s):
                    events.append('FRAME ' + ' '.join(m.groups()))
                elif m := re.fullmatch(r'ValueError: dirty source project: ([A-Za-z0-9_./+-]{1,256})',s):
                    # Map a failure to the pinned manifest without exporting paths.
                    events.append('DIRTY_PROJECT_SHA256 ' + hashlib.sha256(m[1].encode()).hexdigest())
                elif m := re.match(r'File ".*?/\.repo/repo/(subcmds/sync|project|main|command)\.py", line ([0-9]{1,5})',s):
                    events.append('REPO_FRAME '+m[1].replace('/','_')+' '+m[2])
                elif m := re.match(r'(FileNotFoundError|PermissionError|OSError): \[Errno ([0-9]{1,3})\]',s):
                    events.append('REPO_OS_ERROR '+m[1]+' '+m[2])
                elif m := re.match(r'(ValueError|RuntimeError|AssertionError): (.+)',s):
                    # Match against source literals privately, never send raw error text.
                    events.append('ERROR_CLASS '+m[1])
                    if len(diagnostics)<16:
                        diagnostics.append('REASON_SHA256 '+hashlib.sha256(m[2].encode()).hexdigest())
                elif 'CalledProcessError:' in s or 'TimeoutExpired:' in s:
                    for op in ('ls-files','fsck','lfs','checkout','status','manifest','preflight.sh',
                               'apply-aosp-patches.sh','build-aosp.sh','integrate_andarium.py','sync'):
                        if op in s and (op != 'status' or "'status'" in s):
                            events.append('COMMAND_'+op.upper().replace('-','_').replace('.','_'))
                            break
                elif 'hook already exists' in s.lower():
                    events.append('LFS_HOOK_EXISTS')
                elif 'fatal:' in s or s.startswith(('ERROR:', 'error:', 'FAILED:')):
                    if len(diagnostics)<12:
                        diagnostics.append('TOOL_ERROR_SHA256 '+hashlib.sha256(s.encode()).hexdigest())
                elif m := re.match(r'(\w+(?:Error|Exception)):', s):
                    events.append('ERROR_CLASS ' + m[1][:60])
                elif m := re.search(r'\[\s*(?:[0-9]{1,3}%\s+)?(\d{1,9})/\s*(\d{1,9})\]', s):
                    if events and events[-1].startswith('NINJA '):
                        events.pop()
                    events.append('NINJA ' + ' '.join(m.groups()))
                if len(events) > 120:
                    del events[:40]
        for event in summary(events, diagnostics, failures, result.returncode != 0):
            print(event, flush=True)
        sys.exit(result.returncode)
    else:
        raise SystemExit(2)
