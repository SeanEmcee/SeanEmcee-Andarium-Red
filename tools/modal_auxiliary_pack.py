"""Verify and stage a sealed auxiliary-source pack; no Modal calls.

The independent expected SHA-256 comes from the producing job, not the
cache. A cache hit is never a substitute for the original source verifiers.
"""
import argparse
import ctypes
import hashlib
import os
import stat
from time import monotonic
from pathlib import Path
import re
import shutil
import subprocess

from modal_checkpoint_stage import stage_archive
from modal_auxiliary_materialize import PIN

CAP = 1024**3
ROOTS = ('auxiliary-mesa', 'auxiliary-accessibility')


def seal(path):
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= CAP:
        raise ValueError('auxiliary pack size or type invalid')
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def verify(stage, kernarium):
    if subprocess.check_output(['git','-C',str(kernarium),'rev-parse','HEAD'],text=True).strip() != PIN:
        raise ValueError('vendor pin mismatch')
    android = kernarium / 'android/lineage-24'
    for root, script in ((ROOTS[0], 'verify-mesa-venus-source.py'),
                         (ROOTS[1], 'verify-accessibility-source.py')):
        subprocess.run(['python3','-B',str(android/'tools'/script),
                        '--android-root',str(android),'--aosp-source',str(stage/root)],
                       check=True, timeout=120)


def restore(archive, parent, kernarium, expected):
    if not re.fullmatch(r'[0-9a-f]{64}', expected) or seal(archive) != expected:
        raise ValueError('auxiliary pack independent seal mismatch')
    if shutil.disk_usage(parent).free < 4*CAP:
        raise ValueError('insufficient local restore space')
    stage = stage_archive(archive, parent, roots=ROOTS, max_bytes=CAP,
                          max_entries=300000, check=lambda p: verify(p, kernarium))
    print('AUXILIARY_PACK_SEAL=' + expected, flush=True)
    print('AUXILIARY_PACK_BYTES=' + str(archive.stat().st_size), flush=True)
    print('AUXILIARY_PACK_ORIGINAL_VERIFIERS_PASS', flush=True)
    return stage


def rename_exclusive(source, destination):
    """Linux atomic non-replacement; no fallback to overwriting rename."""
    libc = ctypes.CDLL(None, use_errno=True)
    rename = libc.renameat2
    rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    if rename(-100, os.fsencode(source), -100, os.fsencode(destination), 1):
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err), os.fspath(destination))


def deliver(archive, candidate, kernarium, expected, expected_bytes, seconds):
    """Install only missing, independently sealed auxiliary dependencies.

    Caller must supply an exclusive disposable writable candidate (the
    original snapshot is never a target), an immutable/read-only input and
    a provider or process hard timeout. This function never calls Modal,
    copies the base tree, changes Repo metadata, or writes a prepared marker.
    A failed candidate is not eligible for preparation or activation.
    """
    if (type(expected_bytes) is not int or not 0 < expected_bytes <= CAP or
        type(seconds) is not int or not 0 < seconds <= 1800 or
        not isinstance(expected, str) or not re.fullmatch(r'[0-9a-f]{64}', expected)):
        raise ValueError('missing independent auxiliary delivery bounds')
    deadline = monotonic() + seconds

    def remaining():
        left = deadline - monotonic()
        if left <= 0:
            raise TimeoutError('auxiliary delivery deadline expired')
        return left

    if not candidate.is_absolute() or candidate.resolve(strict=True) != candidate:
        raise ValueError('candidate must be an absolute nonredirected directory')
    external = candidate / 'external'
    for path in (candidate, candidate/'.repo', external):
        if path.is_symlink() or not path.is_dir():
            raise ValueError('invalid disposable candidate layout')
    marker = candidate / '.andarium-red-source-checkpoint.json'
    if marker.exists() or marker.is_symlink():
        raise ValueError('refusing to change an already prepared candidate')
    if shutil.disk_usage(external).free < 4 * CAP:
        raise ValueError('insufficient auxiliary staging reserve')
    groups = (('auxiliary-mesa', 'mesa3d-venus'),
              ('auxiliary-accessibility', 'talkback'),
              ('auxiliary-accessibility', 'espeak-ng'))
    for _, name in groups:
        target = external/name
        if target.exists() or target.is_symlink():
            raise FileExistsError('refusing to replace existing auxiliary source: ' + name)

    fd = os.open(archive, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as raw:
        initial = os.fstat(raw.fileno())
        if not stat.S_ISREG(initial.st_mode) or initial.st_size != expected_bytes:
            raise ValueError('auxiliary archive size/type differs from independent receipt')
        full = hashlib.sha256()
        count = 0

        class CheckedStream:
            def read(self, size):
                nonlocal count
                remaining()
                if type(size) is not int or size < 0:
                    raise ValueError('unbounded auxiliary archive read')
                data = raw.read(min(size, expected_bytes-count+1))
                count += len(data)
                if count > expected_bytes:
                    raise ValueError('auxiliary archive exceeds exact byte bound')
                full.update(data)
                remaining()
                return data

        def check(stage):
            final = os.fstat(raw.fileno())
            if (count != expected_bytes or full.hexdigest() != expected or
                (initial.st_size, initial.st_mtime_ns, initial.st_ctime_ns) !=
                (final.st_size, final.st_mtime_ns, final.st_ctime_ns)):
                raise ValueError('auxiliary archive independent seal or length mismatch')
            remaining()
            verify(stage, kernarium)
            remaining()

        stage = stage_archive(CheckedStream(), external, roots=ROOTS,
                              max_bytes=CAP, max_entries=300000, check=check)

    moved = []
    try:
        for group, name in groups:
            source = stage/group/'external'/name
            if source.is_symlink() or source.resolve(strict=True) != source or not source.is_dir():
                raise ValueError('missing or redirected verified dependency root')
        for group, name in groups:
            remaining()
            source, target = stage/group/'external'/name, external/name
            rename_exclusive(source, target)
            moved.append((source, target))
        # Moving checkout roots must not introduce links outside the candidate.
        # The producer retains sole writer ownership of this disposable tree.
        for _, target in moved:
            for parent, dirs, files in os.walk(target, followlinks=False):
                remaining()
                for name in dirs + files:
                    path = Path(parent)/name
                    if path.is_symlink() and not path.resolve(strict=False).is_relative_to(candidate):
                        raise ValueError('installed dependency link escapes candidate')
        android = kernarium/'android/lineage-24'
        for script in ('verify-mesa-venus-source.py','verify-accessibility-source.py'):
            subprocess.run(['python3','-B',str(android/'tools'/script),
                            '--android-root',str(android),'--aosp-source',str(candidate)],
                           check=True,timeout=min(120,remaining()))
        remaining()
    except BaseException:
        # Exclusive reverse publication; never overwrite another path.
        # On ambiguous failure the entire disposable candidate is rejected.
        for source, target in reversed(moved):
            rename_exclusive(target, source)
        shutil.rmtree(stage)
        raise
    shutil.rmtree(stage)
    remaining()
    print('AUXILIARY_DEPENDENCY_DELIVERY_PASS bytes='+str(count)+' sha256='+expected,flush=True)
    print('ORIGINAL_INSTALLED_MESA_ACCESSIBILITY_VERIFIERS_PASS; NO_PREPARED_MARKER',flush=True)



if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--archive', required=True, type=Path)
    p.add_argument('--parent', type=Path)
    p.add_argument('--deliver-to', type=Path)
    p.add_argument('--bytes', type=int)
    p.add_argument('--seconds', type=int)
    p.add_argument('--kernarium', required=True, type=Path)
    p.add_argument('--seal', required=True)
    a = p.parse_args()
    if a.deliver_to is not None and a.parent is None:
        deliver(a.archive, a.deliver_to, a.kernarium.resolve(strict=True), a.seal, a.bytes, a.seconds)
    elif a.parent is not None and a.deliver_to is None and a.bytes is None and a.seconds is None:
        restore(a.archive, a.parent, a.kernarium.resolve(strict=True), a.seal)
    else:
        p.error('choose legacy staging or bounded delivery to a disposable candidate')
