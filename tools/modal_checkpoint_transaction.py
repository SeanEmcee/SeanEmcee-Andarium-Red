"""Integrate bounded checkpoint transport and staged streaming restore.

A local transaction and planning contract, not a launch authority. Actual
account storage, guest free space, external writer exclusion, original source
and kernel verifiers, toolchain identity, throughput and provider timeouts
must be supplied from independent evidence. No automatic activation.
"""
from dataclasses import dataclass
import io
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic

from modal_checkpoint_stage import check_prepared, stage_archive
from modal_checkpoint_transport import (CHUNK, MANIFEST_CAP, ScopedMountStore,
                                        identity, publish, verified_chunks)

GIB = 1024**3
ROOTS = ('aosp17', 'Kernarium', 'kernel', 'producer', 'logs')


@dataclass(frozen=True)
class Reservation:
    payload: int
    expanded: int
    entries: int
    remote_overhead: int
    stage_overhead: int
    account_used: int
    outstanding_bytes: int
    account_ceiling: int
    account_reserve: int
    guest_free: int
    resume_headroom: int
    upload_bps: int
    download_bps: int
    fixed_seconds: int
    publish_seconds: int
    restore_seconds: int

    def validate(self):
        values = vars(self)
        if any(type(v) is not int or v < 0 for v in values.values()):
            raise ValueError('invalid reservation evidence')
        if any(values[k] == 0 for k in ('payload', 'expanded', 'entries',
                'upload_bps', 'download_bps', 'publish_seconds', 'restore_seconds')):
            raise ValueError('missing measured or approved bounds')
        chunks = (self.payload + CHUNK - 1) // CHUNK
        if chunks > 32768 or self.remote_overhead < 4096 * (chunks + 2):
            raise ValueError('remote metadata reservation inadequate')
        if self.stage_overhead < 4096 * self.entries:
            raise ValueError('staging metadata reservation inadequate')
        if self.account_reserve < GIB or self.account_ceiling > 1024 * GIB:
            raise ValueError('storage allowance margin missing')
        if self.account_used + self.outstanding_bytes + self.remote_bytes + self.account_reserve > self.account_ceiling:
            raise ValueError('aggregate account storage reservation exceeded')
        if self.resume_headroom < 80 * GIB:
            raise ValueError('original prepared-source resume headroom missing')
        if self.expanded + self.stage_overhead + self.resume_headroom > self.guest_free:
            raise ValueError('guest space cannot hold restored tree plus compile reserve')
        # Rate floors must be end-to-end measurements, including SDK overhead.
        # Upload verification reads back every byte; restore reads it again.
        up = (self.payload + self.upload_bps - 1) // self.upload_bps
        down = (self.payload + self.download_bps - 1) // self.download_bps
        if up + down + self.fixed_seconds > self.publish_seconds:
            raise ValueError('publish including readback cannot fit allotted time')
        if down + self.fixed_seconds > self.restore_seconds:
            raise ValueError('restore cannot fit allotted time')
        return self

    @property
    def remote_bytes(self):
        return self.payload + MANIFEST_CAP + self.remote_overhead


class DeadlineStore:
    """Cooperative deadline checks; external hard timeout is still required."""
    def __init__(self, store, deadline):
        self.store, self.deadline = store, deadline

    def check(self):
        if monotonic() >= self.deadline:
            raise TimeoutError('checkpoint deadline reached')

    def put_once(self, path, data):
        self.check()
        self.store.put_once(path, data)
        self.check()

    def read(self, path):
        self.check()
        for block in self.store.read(path):
            self.check()
            yield block
        self.check()


class ChunkReader(io.RawIOBase):
    def __init__(self, chunks):
        super().__init__()
        self.chunks = iter(chunks)
        self.pending = memoryview(b'')

    def readable(self):
        return True

    def readinto(self, buffer):
        if not len(buffer):
            return 0
        if not self.pending:
            try:
                self.pending = memoryview(next(self.chunks))
            except StopIteration:
                return 0
        n = min(len(buffer), len(self.pending))
        buffer[:n] = self.pending[:n]
        self.pending = self.pending[n:]
        return n


def verify_layout(root, ident, verify_inputs):
    identity(ident)
    check_prepared(root, phase=ident.get('phase', 'build-resume'))
    for name in ROOTS:
        path = root / name
        if path.is_symlink() or not path.is_dir():
            raise ValueError('missing complete workspace root: ' + name)
    # The verifier must obtain actual identity from the tree and independently
    # verified environment; it must not simply echo the expected identity.
    actual = verify_inputs(root)
    identity(actual)
    if actual != ident:
        raise ValueError('prepared source/kernel/toolchain verification mismatch')


def capture(store, generation, ident, root, limits, *, verify_inputs, quiescent, deadline=None):
    started = monotonic()
    limits.validate()
    identity(ident)
    root = Path(root)
    end = started + limits.publish_seconds
    if deadline is not None:
        end = min(end, deadline)
    guard = DeadlineStore(store, end)
    guard.check()
    if not quiescent():
        raise ValueError('writers not quiescent')
    verify_layout(root, ident, verify_inputs)
    guard.check()
    proc = subprocess.Popen(['tar', '--format=pax', '--sort=name',
                             '--pax-option=delete=atime,delete=ctime',
                             '--xattrs', '--acls', '--selinux', '-cf', '-', '-C',
                             str(root), *ROOTS], stdout=subprocess.PIPE)
    class Source:
        def read(self, n):
            guard.check()
            data = proc.stdout.read(n)
            guard.check()
            if not data:
                if proc.wait(timeout=max(0.01, guard.deadline - monotonic())) != 0:
                    raise OSError('archive producer failed')
                if not quiescent():
                    raise ValueError('writers restarted during capture')
                verify_layout(root, ident, verify_inputs)
                guard.check()
            return data
    try:
        return publish(guard, generation, ident, Source(), limits.payload, limits.remote_bytes)
    finally:
        proc.stdout.close()
        if proc.poll() is None:
            proc.kill()
        proc.wait()


def capture_scoped_mount(mount, generation, ident, root, limits, *,
                         verify_inputs, quiescent, commit_seconds):
    """Capture directly to an already verified exclusive Volume v2 sub-path.

    Caller must ensure the build cannot write here, reserve the entire
    generation including incomplete writes, and enforce a provider timeout
    covering capture and commit. This function does not mount or allocate.
    Returned seal is eligible for independent remote verification only.
    """
    started = monotonic()
    limits.validate()
    end = started + limits.publish_seconds
    if type(commit_seconds) is not int or not 0 < commit_seconds < limits.publish_seconds:
        raise ValueError('missing bounded persistent commit window')
    from dataclasses import replace
    # Reserve commit time inside, not in addition to, the approved window.
    capture_limits = replace(limits, publish_seconds=limits.publish_seconds-commit_seconds)
    capture_limits.validate()
    with ScopedMountStore(mount,generation,limits.remote_bytes) as store:
        seal = capture(store,generation,ident,root,capture_limits,
                       verify_inputs=verify_inputs,quiescent=quiescent,
                       deadline=end-commit_seconds)
    # Modal documents sync of a Volume v2 mountpoint as a persistent commit.
    # No receipt is returned on timeout/error. Local sync is NOT independent
    # remote readback; the orchestrator must retrieve and authenticate the
    # entire generation after the commit before it becomes resumable.
    remaining = min(commit_seconds, end-monotonic())
    if remaining <= 0:
        raise TimeoutError('persistent commit deadline reached')
    subprocess.run(['sync',os.fspath(mount)],check=True,timeout=remaining)
    if monotonic() >= end:
        raise TimeoutError('persistent commit completed after deadline')
    return seal


def available_bytes(path):
    fs = os.statvfs(path)
    return fs.f_bavail * fs.f_frsize


def recover(store, generation, ident, seal, parent, limits, *, verify_inputs):
    limits.validate()
    identity(ident)
    # No second complete archive on guest disk. Each chunk is authenticated
    # before tar sees it; final digest is checked before stage is returned.
    if available_bytes(parent) < limits.expanded + limits.stage_overhead + limits.resume_headroom:
        raise ValueError('actual staging filesystem insufficient')
    guard = DeadlineStore(store, monotonic() + limits.restore_seconds)
    def check(stage):
        guard.check()
        verify_layout(stage, ident, verify_inputs)
        if available_bytes(parent) < limits.resume_headroom:
            raise ValueError('actual guest resume reserve no longer available')
        guard.check()
    with io.BufferedReader(ChunkReader(verified_chunks(guard, generation, ident, seal, limits.payload))) as stream:
        return stage_archive(stream, parent, roots=ROOTS, max_bytes=limits.expanded,
                             max_entries=limits.entries, check=check)


def selftest():
    import hashlib
    import json
    import tempfile
    from dataclasses import replace
    from unittest.mock import patch
    from modal_checkpoint_stage import EXPECTED_CHECKPOINT
    from modal_checkpoint_transport import PINS, prefix, digest, encode
    class Store:
        def __init__(self): self.objects = {}
        def put_once(self, path, data):
            if path in self.objects: raise FileExistsError(path)
            self.objects[path] = data
        def read(self, path): yield self.objects[path]
    def reject(fn):
        try: fn()
        except (ValueError, OSError, KeyError): return
        raise AssertionError('unsafe transaction accepted')
    limits = Reservation(2*CHUNK, CHUNK, 1000, 1024**2, 8*1024**2,
                         146*GIB, 0, 1024*GIB, GIB, 100*GIB, 80*GIB,
                         CHUNK, CHUNK, 5, 30, 30).validate()
    for change in ({'account_used':1024*GIB}, {'outstanding_bytes':900*GIB},
                   {'guest_free':80*GIB}, {'resume_headroom':79*GIB},
                   {'remote_overhead':0}, {'stage_overhead':0},
                   {'publish_seconds':1}, {'restore_seconds':1}, {'upload_bps':0}):
        reject(lambda: replace(limits, **change).validate())
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        workspace = base / 'work'; workspace.mkdir()
        for name in ROOTS: (workspace/name).mkdir()
        aosp = workspace/'aosp17'
        (aosp/'.repo').mkdir()
        (aosp/'.andarium-red-source-checkpoint.json').write_text(json.dumps(EXPECTED_CHECKPOINT))
        (aosp/'input').write_text('source')
        (aosp/'build.ninja').write_text('builddir = out/andarium-red-userdebug\nrule copy\n  command = cp $in $out\nbuild out/andarium-red-userdebug/artifact: copy input\n')
        (workspace/'Kernarium'/'overlay').write_text('modified vendor')
        (workspace/'kernel'/'Image').write_bytes(b'fixture kernel')
        (workspace/'producer'/'toolchain').write_text('fixture toolchain')
        (workspace/'logs'/'compile.log').write_text('fixture compiler log')
        subprocess.check_call(['ninja'], cwd=aosp)
        def verifier(root):
            return PINS | {
                'prepared_source_sha256':hashlib.sha256((root/'aosp17'/'input').read_bytes()+(root/'Kernarium'/'overlay').read_bytes()).hexdigest(),
                'kernel_sha256':digest((root/'kernel'/'Image').read_bytes()),
                'toolchain_sha256':digest((root/'producer'/'toolchain').read_bytes())}
        ident = verifier(workspace)
        # Source-only producer exits before creating compiler outputs.
        # Authenticate phase in the sealed manifest; legacy identities
        # retain the stricter build-resume requirements.
        from modal_checkpoint_stage import check_prepared
        prepared = base/'prepared'; prepared.mkdir()
        for name in ROOTS: (prepared/name).mkdir()
        source = prepared/'aosp17'; (source/'.repo').mkdir()
        (source/'.andarium-red-source-checkpoint.json').write_text(json.dumps(EXPECTED_CHECKPOINT))
        (source/'input').write_text('prepared source')
        def source_verifier(root):
            assert (root/'aosp17'/'input').read_text() == 'prepared source'
            return ident | {'phase':'source-prepared'}
        phase_ident = source_verifier(prepared)
        reject(lambda: check_prepared(prepared))
        reject(lambda: identity(ident | {'phase':'unknown'}))
        check_prepared(prepared, phase='source-prepared')
        phase_store = Store()
        phase_seal = capture(phase_store, 'source-only', phase_ident, prepared, limits,
            verify_inputs=source_verifier, quiescent=lambda:True)
        with patch(__name__ + '.available_bytes', return_value=100*GIB):
            phase_stage = recover(phase_store,'source-only',phase_ident,phase_seal,
                base,limits,verify_inputs=source_verifier)
            reject(lambda: recover(phase_store,'source-only',ident,phase_seal,
                base,limits,verify_inputs=lambda _:ident))
        assert not (phase_stage/'aosp17'/'out').exists()
        reject(lambda: check_prepared(phase_stage))
        reject(lambda: check_prepared(workspace,phase='source-prepared'))
        (source/'out').symlink_to(workspace/'aosp17'/'out')
        reject(lambda: check_prepared(prepared,phase='source-prepared'))
        print('PASS: source-only checkpoint capture and restore, sealed phase separation, legacy build-resume gate')
        s = Store()
        # Source verification must be included in the publication window.
        clock = [0]
        def slow_verifier(root):
            actual = verifier(root)
            clock[0] = limits.publish_seconds
            return actual
        with (patch(__name__ + '.monotonic', side_effect=lambda:clock[0]),
              patch(__name__ + '.subprocess.Popen') as spawn):
            reject(lambda: capture(s, 'expired', ident, workspace, limits,
                verify_inputs=slow_verifier, quiescent=lambda:True))
            spawn.assert_not_called()
        assert not s.objects
        # Scoped capture and sync share a single absolute deadline.
        late_mount = base/'late-mount'; late_mount.mkdir()
        clock[0] = 0
        def late_capture(*args, **kwargs):
            assert kwargs['deadline'] == limits.publish_seconds-5
            clock[0] = limits.publish_seconds
            return 'unused-seal'
        with (patch(__name__ + '.monotonic', side_effect=lambda:clock[0]),
              patch(__name__ + '.capture', side_effect=late_capture),
              patch(__name__ + '.subprocess.run') as sync):
            reject(lambda: capture_scoped_mount(late_mount,'late',ident,
                workspace,limits,verify_inputs=verifier,
                quiescent=lambda:True,commit_seconds=5))
            sync.assert_not_called()
        print('PASS: initial verification and scoped commit share absolute publication deadline')
        reject(lambda: capture(s, 'busy', ident, workspace, limits, verify_inputs=verifier, quiescent=lambda:False))
        assert not s.objects
        seal = capture(s, 'fixture', ident, workspace, limits, verify_inputs=verifier, quiescent=lambda:True)
        original = dict(s.objects)
        # Actual mounted-path capture and sync on disposable POSIX storage.
        # Independent file reader stands in for the remote read-only API;
        # no claim about Modal durability or throughput from this test.
        mount=base/'mounted-generation';mount.mkdir()
        mounted_seal=capture_scoped_mount(mount,'mounted',ident,workspace,limits,
            verify_inputs=verifier,quiescent=lambda:True,commit_seconds=5)
        class ReadOnlyMounted:
            def read(self,path):
                name=path.removeprefix(prefix('mounted'))
                if '/' in name or name==path:
                    raise ValueError('unexpected test path')
                yield (mount/name).read_bytes()
        mounted_payload=b''.join(verified_chunks(ReadOnlyMounted(),'mounted',ident,
                                mounted_seal,limits.payload))
        assert mounted_payload
        failed_mount=base/'failed-commit';failed_mount.mkdir()
        # Actual publication runs; inject only the commit failure to verify
        # that the caller receives no success seal and cannot activate it.
        original_run=subprocess.run
        def fail_sync(args,*a,**kw):
            if args[0]=='sync':
                raise subprocess.CalledProcessError(1,args)
            return original_run(args,*a,**kw)
        with patch.object(subprocess,'run',side_effect=fail_sync):
            try:
                capture_scoped_mount(failed_mount,'failed-commit',ident,workspace,limits,
                    verify_inputs=verifier,quiescent=lambda:True,commit_seconds=5)
            except subprocess.CalledProcessError:
                pass
            else:
                raise AssertionError('failed persistent commit returned a success seal')
        assert (failed_mount/'attempt.json').is_file()
        print('PASS: real scoped archive capture and sync, independent local readback and failed commit rejection')
        # CI's small filesystem cannot represent an actual 80 GiB guest reserve.
        # Mock only the capacity observation; extraction and Ninja are real.
        with patch(__name__ + '.available_bytes', return_value=1):
            reject(lambda: recover(s, 'fixture', ident, seal, base, limits, verify_inputs=verifier))
        with patch(__name__ + '.available_bytes', return_value=100*GIB):
            stage = recover(s, 'fixture', ident, seal, base, limits, verify_inputs=verifier)
        assert (stage/'logs'/'compile.log').read_text() == 'fixture compiler log'
        workspace.rename(base/'previous')
        stage.rename(workspace)
        assert 'no work to do' in subprocess.check_output(['ninja'], cwd=workspace/'aosp17', text=True)
        assert (base/'previous'/'aosp17'/'input').read_text() == 'source'
        # A self-consistent manifest seal with the wrong aggregate hash must
        # still fail after tar's end marker, and remove the private stage.
        manifest_path = prefix('fixture')+'manifest.json'
        m = json.loads(s.objects[manifest_path]); m['sha256'] = '0'*64
        raw = encode(m); s.objects[manifest_path] = raw
        before = set(base.glob('.andarium-stage-*'))
        with patch(__name__ + '.available_bytes', return_value=100*GIB):
            reject(lambda:recover(s, 'fixture', ident, digest(raw), base, limits, verify_inputs=verifier))
        assert set(base.glob('.andarium-stage-*')) == before
        s.objects = original
        with patch(__name__ + '.available_bytes', return_value=100*GIB):
            reject(lambda:recover(s, 'fixture', ident, seal, base, limits, verify_inputs=lambda _:ident|{'kernel_sha256':'b'*64}))
        with patch(__name__ + '.available_bytes', side_effect=[100*GIB, 79*GIB]):
            reject(lambda:recover(s, 'fixture', ident, seal, base, limits, verify_inputs=verifier))
        assert set(base.glob('.andarium-stage-*')) == before
        assert s.objects == original
    print('PASS: integrated streaming capture/restore, real Ninja resume, identity and final digest rejection, storage/time reservation fixtures; local only')


if __name__ == '__main__':
    if sys.argv[1:] == ['--selftest']:
        selftest()
    else:
        raise SystemExit('no allocation, remote execution or activation entry point')
