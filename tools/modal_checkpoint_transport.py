"""Immutable bounded checkpoint transport, not an Android build or launch gate.

The caller must stop all writers, produce a complete archive of the prepared
source changes and Ninja state, and verify the restored source with the original
producer. This module does not extract archives or allocate compute.
"""
import hashlib
import io
import json
import os
import re
import stat
import sys

PREFIX = 'andarium-build-checkpoints/v1/'
CHUNK = 16 * 1024**2
MANIFEST_CAP = 8 * 1024**2
SHA = re.compile(r'[0-9a-f]{64}\Z')
PINS = {'red': '9c8ef6179fc2eac39b206f6afdd2beff350aa999',
        'kernarium': 'fbe12ee72d195f0241c4fc24090a98b259026604',
        'snapshot': 'im-01M83T5HTZS15J4ARK4DE1JYMA',
        'variant': 'userdebug', 'build_number': '1001',
        'source_path': '/work/aosp17', 'out_path': '/work/aosp17/out/andarium-red-userdebug'}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def prefix(generation):
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,79}', generation):
        raise ValueError('invalid generation')
    return PREFIX + generation + '/'


def identity(value):
    keys = ('prepared_source_sha256', 'kernel_sha256', 'toolchain_sha256')
    if not isinstance(value, dict):
        raise ValueError('invalid build identity')
    expected = set(PINS) | set(keys)
    if set(value) not in (expected, expected | {'phase'}):
        raise ValueError('invalid build identity')
    if 'phase' in value and value['phase'] not in ('source-prepared', 'build-resume'):
        raise ValueError('invalid checkpoint phase')
    if any(value[k] != v for k, v in PINS.items()) or any(not isinstance(value[k], str) or not SHA.fullmatch(value[k]) for k in keys):
        raise ValueError('build identity mismatch')


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode('utf-8')


def read_exact(store, path, cap):
    data = bytearray()
    for block in store.read(path):
        if not isinstance(block, bytes) or len(block) > cap - len(data):
            raise ValueError('oversized or invalid object')
        data.extend(block)
    return bytes(data)


def put_verified(store, path, data):
    store.put_once(path, data)
    if read_exact(store, path, len(data)) != data:
        raise ValueError('object readback mismatch')


def publish(store, generation, ident, source, payload_cap, reserved_bytes):
    """Single writer, immutable generation. Interrupted uploads stay uncommitted.

    Caller must reserve payload, metadata, prior generations and orphan bytes
    against actual account storage. The reserve is not itself a provider quota.
    """
    identity(ident)
    if type(payload_cap) is not int or type(reserved_bytes) is not int or not 0 < payload_cap <= reserved_bytes - MANIFEST_CAP:
        raise ValueError('missing storage reservation')
    if (payload_cap + CHUNK - 1) // CHUNK > 32768:
        raise ValueError('too many checkpoint objects')
    root = prefix(generation)
    put_verified(store, root + 'attempt.json', encode({'identity': ident, 'payload_cap': payload_cap}))
    rows, total, full = [], 0, hashlib.sha256()
    while True:
        data = source.read(min(CHUNK, payload_cap - total + 1))
        if not data:
            break
        if not isinstance(data, bytes) or len(data) > CHUNK or total + len(data) > payload_cap or len(rows) >= 32768:
            raise ValueError('checkpoint exceeds reservation')
        path = root + f'{len(rows):08d}.bin'
        put_verified(store, path, data)
        rows.append({'bytes': len(data), 'sha256': digest(data)})
        total += len(data)
        full.update(data)
    if not rows:
        raise ValueError('empty checkpoint')
    manifest = encode({'schema': 1, 'identity': ident, 'chunks': rows, 'bytes': total, 'sha256': full.hexdigest()})
    if len(manifest) + 4096 > MANIFEST_CAP:
        raise ValueError('manifest exceeds reservation')
    put_verified(store, root + 'manifest.json', manifest)
    return digest(manifest)


def verified_chunks(store, generation, ident, seal, payload_cap):
    """Authenticate the manifest first, then each chunk before yielding it.

    Consumers must exhaust the iterator and discard private staging on failure.
    No activation or execution until the final digest has been verified.
    """
    identity(ident)
    if not isinstance(seal, str) or not SHA.fullmatch(seal) or type(payload_cap) is not int or payload_cap <= 0:
        raise ValueError('invalid restore bounds or seal')
    root = prefix(generation)
    raw = read_exact(store, root + 'manifest.json', MANIFEST_CAP)
    if digest(raw) != seal:
        raise ValueError('manifest seal mismatch')
    m = json.loads(raw)
    if set(m) != {'schema', 'identity', 'chunks', 'bytes', 'sha256'} or m['schema'] != 1 or m['identity'] != ident:
        raise ValueError('manifest identity mismatch')
    rows = m['chunks']
    if not isinstance(rows, list) or not 0 < len(rows) <= 32768 or type(m['bytes']) is not int or not 0 < m['bytes'] <= payload_cap or not SHA.fullmatch(m['sha256']):
        raise ValueError('invalid manifest bounds')
    total = 0
    for row in rows:
        if set(row) != {'bytes', 'sha256'} or type(row['bytes']) is not int or not 0 < row['bytes'] <= CHUNK or not SHA.fullmatch(row['sha256']):
            raise ValueError('invalid chunk entry')
        total += row['bytes']
    if total != m['bytes']:
        raise ValueError('invalid manifest total')
    full = hashlib.sha256()
    for i, row in enumerate(rows):
        data = read_exact(store, root + f'{i:08d}.bin', row['bytes'])
        if len(data) != row['bytes'] or digest(data) != row['sha256']:
            raise ValueError('chunk integrity failure')
        full.update(data)
        yield data
    if full.hexdigest() != m['sha256']:
        raise ValueError('checkpoint integrity failure')


def restore(store, generation, ident, seal, destination, payload_cap):
    """Write only to a fresh staging sink; discard on any failure."""
    total = 0
    for data in verified_chunks(store, generation, ident, seal, payload_cap):
        if destination.write(data) != len(data):
            raise OSError('short restore write')
        total += len(data)
    return total


class ModalVolumeStore:
    """Adapter for an already authorized existing Volume; no create/overwrite.

    One external writer and a unique generation are mandatory. Atomic remote
    non-overwrite and full-size persistence are not proven by local tests.
    """
    def __init__(self, volume):
        self.volume = volume

    def put_once(self, path, data):
        if not path.startswith(PREFIX):
            raise ValueError('outside checkpoint prefix')
        with self.volume.batch_upload(force=False) as batch:
            batch.put_file(io.BytesIO(data), '/' + path)

    def read(self, path):
        if not path.startswith(PREFIX):
            raise ValueError('outside checkpoint prefix')
        return self.volume.read_file(path)


class ScopedMountStore:
    """Store one new generation inside a pre-scoped, exclusive Volume mount.

    No provider allocation. Caller must verify mount scope, sole writer,
    account reserve and the external timeout. This is a writer byte cap,
    not a quota for arbitrary processes or the underlying Volume.
    Do not give the build process write access to this mount.
    """
    def __init__(self, mount, generation, reserved_bytes):
        self.root = prefix(generation)
        if type(reserved_bytes) is not int or reserved_bytes <= MANIFEST_CAP:
            raise ValueError('missing mounted store reservation')
        self.limit = reserved_bytes
        self.used = 0
        self.fd = os.open(mount, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if os.listdir(self.fd):
                raise ValueError('generation mount must be empty')
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _name(self, path):
        if not isinstance(path, str) or not path.startswith(self.root):
            raise ValueError('outside reserved generation')
        name = path[len(self.root):]
        if name in ('attempt.json', 'manifest.json'):
            return name, MANIFEST_CAP
        if not re.fullmatch(r'[0-9]{8}\.bin', name) or int(name[:8]) >= 32768:
            raise ValueError('invalid checkpoint object')
        return name, CHUNK

    def put_once(self, path, data):
        name, cap = self._name(path)
        if not isinstance(data, bytes) or not 0 < len(data) <= cap:
            raise ValueError('invalid checkpoint object size')
        # Reserve a conservative 4 KiB of metadata per object, including
        # failed writes; never release reservation on ambiguous failure.
        charge = len(data) + 4096
        if charge > self.limit - self.used:
            raise ValueError('mounted generation byte reservation exceeded')
        self.used += charge
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=self.fd)
        with os.fdopen(fd, 'wb') as f:
            if f.write(data) != len(data):
                raise OSError('short checkpoint write')
        # put_verified performs bounded readback. The caller separately
        # commits the complete mount and verifies independent remote reads.

    def read(self, path):
        name, cap = self._name(path)
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=self.fd)
        with os.fdopen(fd, 'rb') as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or not 0 < st.st_size <= cap or st.st_nlink != 1:
                raise ValueError('invalid mounted checkpoint object')
            total = 0
            while True:
                block = f.read(min(1024**2, cap - total + 1))
                if not block:
                    break
                total += len(block)
                if total > cap:
                    raise ValueError('checkpoint object grew beyond cap')
                yield block
            if total != st.st_size:
                raise ValueError('checkpoint object changed while reading')


def mounted_selftest():
    """Actual POSIX backing store; not evidence of provider persistence."""
    import tempfile
    from pathlib import Path
    def reject(fn):
        try:
            fn()
        except (ValueError, OSError):
            return
        raise AssertionError('unsafe mounted store operation accepted')
    ident = PINS | {k: 'a'*64 for k in
                    ('prepared_source_sha256', 'kernel_sha256', 'toolchain_sha256')}
    payload = b'a'*CHUNK + b'tail'
    reserve = len(payload) + MANIFEST_CAP + 4*4096
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        generation = root/'new'
        generation.mkdir()
        outside = root/'outside'
        outside.write_bytes(b'untouched')
        with ScopedMountStore(generation, 'new', reserve) as store:
            seal = publish(store, 'new', ident, io.BytesIO(payload), len(payload), reserve)
            original = {p.name:p.read_bytes() for p in generation.iterdir()}
            reject(lambda:store.put_once(prefix('new')+'attempt.json',b'overwrite'))
            reject(lambda:store.put_once(prefix('other')+'00000000.bin',b'wrong'))
            reject(lambda:store.put_once(prefix('new')+'../outside',b'escape'))
            reject(lambda:store.put_once(prefix('new')+'32768000.bin',b'wrong'))
            reject(lambda:store.put_once(prefix('new')+'00000002.bin',b'x'*(CHUNK+1)))
            (generation/'00000003.bin').symlink_to(outside)
            reject(lambda:store.put_once(prefix('new')+'00000003.bin',b'overwrite'))
            reject(lambda:list(store.read(prefix('new')+'00000003.bin')))
            (generation/'00000003.bin').unlink()
            os.link(outside,generation/'00000003.bin')
            reject(lambda:list(store.read(prefix('new')+'00000003.bin')))
            (generation/'00000003.bin').unlink()
            out=io.BytesIO()
            assert restore(store,'new',ident,seal,out,len(payload))==len(payload)
            assert out.getvalue()==payload
            assert {p.name:p.read_bytes() for p in generation.iterdir()}==original
        reject(lambda:ScopedMountStore(generation,'new',reserve))
        assert outside.read_bytes()==b'untouched'
        failed=root/'failed';failed.mkdir()
        with ScopedMountStore(failed,'failed',MANIFEST_CAP+4096) as store:
            # Cap must be enforced even if a caller supplies an oversized
            # publish reservation. No manifest can follow a failed write.
            reject(lambda:publish(store,'failed',ident,io.BytesIO(payload),
                                  len(payload),reserve))
            assert not (failed/'manifest.json').exists()
            assert sum(p.stat().st_size for p in failed.iterdir()) <= store.limit
        assert outside.read_bytes()==b'untouched'
    print('PASS: actual scoped filesystem checkpoint, strict byte cap, no overwrite, path/link rejection and incomplete generation rejection')


def selftest():
    class Store:
        def __init__(self): self.objects = {}
        def put_once(self, path, data):
            if path in self.objects: raise FileExistsError(path)
            self.objects[path] = data
        def read(self, path): yield self.objects[path]
    def reject(fn):
        try: fn()
        except (ValueError, OSError, KeyError): return
        raise AssertionError('invalid checkpoint accepted')
    s = Store()
    ident = PINS | {k: 'a'*64 for k in ('prepared_source_sha256', 'kernel_sha256', 'toolchain_sha256')}
    payload = b'a'*CHUNK + b'tail'
    cap = len(payload)
    reserve = cap + MANIFEST_CAP
    seal = publish(s, 'first', ident, io.BytesIO(payload), cap, reserve)
    original = dict(s.objects)
    out = io.BytesIO()
    assert restore(s, 'first', ident, seal, out, cap) == cap and out.getvalue() == payload
    reject(lambda: publish(s, 'first', ident, io.BytesIO(payload), cap, reserve))
    assert s.objects == original
    reject(lambda: publish(s, 'too-big', ident, io.BytesIO(payload), cap-1, reserve))
    assert prefix('too-big')+'manifest.json' not in s.objects
    reject(lambda: publish(s, 'no-room', ident, io.BytesIO(payload), cap, reserve-1))
    reject(lambda: publish(s, '../bad', ident, io.BytesIO(payload), cap, reserve))
    reject(lambda: restore(s, 'first', ident | {'kernel_sha256':'b'*64}, seal, io.BytesIO(), cap))
    reject(lambda: restore(s, 'first', ident, 'b'*64, io.BytesIO(), cap))
    reject(lambda: restore(s, 'first', ident, seal, io.BytesIO(), cap-1))
    reject(lambda: restore(s, 'too-big', ident, seal, io.BytesIO(), cap))
    s.objects[prefix('first')+'00000001.bin'] = b'evil'
    reject(lambda: restore(s, 'first', ident, seal, io.BytesIO(), cap))
    s.objects = original
    assert restore(s, 'first', ident, seal, io.BytesIO(), cap) == cap
    print('PASS: bounded multi-chunk checkpoint, sealed restore, interrupted/oversize/identity/corruption rejection; local fixtures only')
    # Real Ninja fixture, not an Android/Soong compilation. Preserve the same
    # working directory and archive metadata, then prove an incremental rebuild.
    import subprocess
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / 'a').write_text('alpha')
        (root / 'b').write_text('beta')
        (root / 'build.ninja').write_text(
            'builddir = out/andarium-red-userdebug\n'
            'rule copy\n  command = cp $in $out\n'
            'build out/andarium-red-userdebug/a: copy a\n'
            'build out/andarium-red-userdebug/b: copy b\n')
        def run(*args):
            return subprocess.check_output(args, cwd=root, text=True)
        assert 'cp a' in run('ninja')
        archive = subprocess.check_output(['tar', '--format=pax', '-cf', '-', 'out'], cwd=root)
        fixture = Store()
        fixture_seal = publish(fixture, 'ninja', ident, io.BytesIO(archive), len(archive), len(archive)+MANIFEST_CAP)
        (root / 'out').rename(root / 'old-out')
        stage = root / 'restore.tar'
        with stage.open('xb') as sink:
            restore(fixture, 'ninja', ident, fixture_seal, sink, len(archive))
        # Only this locally produced, trusted fixture archive is extracted.
        run('tar', '-xf', str(stage))
        assert 'no work to do' in run('ninja')
        (root / 'a').write_text('changed')
        rebuilt = run('ninja')
        assert 'cp a' in rebuilt and 'cp b' not in rebuilt
        assert (root / 'out/andarium-red-userdebug/a').read_text() == 'changed'
        assert (root / 'out/andarium-red-userdebug/b').read_text() == 'beta'
    print('PASS: real local Ninja no-op resume and selective rebuild after sealed checkpoint restore')


if __name__ == '__main__':
    if sys.argv[1:] == ['--selftest']:
        selftest()
    elif sys.argv[1:] == ['--mounted-selftest']:
        mounted_selftest()
    else:
        raise SystemExit('no provider execution entry point')
