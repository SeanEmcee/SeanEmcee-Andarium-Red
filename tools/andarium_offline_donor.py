#!/usr/bin/env python3
"""Andarium V5 offline donor inspection. No network or archive extraction.
Run within a network-isolated Linux namespace for Git store probes.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import time

PINS = {
    '0722cffe32712d284ddd3e04dcb1d34381f20fda': (5705248, 'runextractor'),
    '0018ad1e20f62a4bb426908c9397ee1253954cd5': (19, 'ipcstat.h'),
}
REFERENCE = '0018ad1e20f62a4bb426908c9397ee1253954cd5'
REFERENCE_SHA256 = 'd4d0a193a653131def47e5f9e099dc089b1407d8936578def78080a6dce4876d'
MAX_ENTRIES = 50000
MAX_READ = 32 * 1024**2
MAX_SECONDS = 90


def verify(raw, oid):
    size, _ = PINS[oid]
    if len(raw) != size or hashlib.sha1(b'blob ' + str(size).encode() + b'\0' + raw).hexdigest() != oid:
        return False
    return oid != REFERENCE or hashlib.sha256(raw).hexdigest() == REFERENCE_SHA256


def read_local(path, size):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size != size:
            return None
        raw = f.read(size + 1)
    return raw if len(raw) == size else None


def retain(out, oid, raw):
    if not verify(raw, oid):
        raise ValueError('unverified object')
    out.mkdir(mode=0o700, parents=False, exist_ok=True)
    if out.is_symlink() or not out.is_dir():
        raise ValueError('unsafe destination')
    dest = out / oid
    fd, tmp = tempfile.mkstemp(dir=out, prefix='.verified-')
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.link(tmp, dest)  # atomic publication, never overwrite
            state = 'NEW'
        except FileExistsError:
            state = 'ALREADY_RETAINED'
        stored = read_local(dest, len(raw))
        if stored is None or not verify(stored, oid) or stored != raw:
            raise ValueError('retained content mismatch')
        return state
    finally:
        os.unlink(tmp)


def git_probe(store, oid, deadline):
    """Use a fresh offline namespace, even if the caller's environment is online."""
    size, _ = PINS[oid]
    env = {'PATH': '/usr/bin:/bin', 'LANG': 'C', 'HOME': '/nonexistent',
           'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': '/dev/null',
           'GIT_NO_LAZY_FETCH': '1', 'GIT_NO_REPLACE_OBJECTS': '1',
           'GIT_ALLOW_PROTOCOL': '', 'GIT_TERMINAL_PROMPT': '0'}
    base = ['/usr/bin/unshare', '--user', '--map-root-user', '--net', '--',
            '/usr/bin/git', '--no-replace-objects', '--git-dir='+str(store), 'cat-file']
    def run(args, cap):
        left = min(8, deadline-time.monotonic())
        if left <= 0:
            raise TimeoutError('scan deadline')
        # File size is independently capped by the child RLIMIT_FSIZE.
        import resource
        def limit():
            resource.setrlimit(resource.RLIMIT_FSIZE, (cap, cap))
        with tempfile.TemporaryFile() as f:
            r = subprocess.run(base+args, env=env, stdin=subprocess.DEVNULL,
                               stdout=f, stderr=subprocess.DEVNULL, timeout=left,
                               preexec_fn=limit)
            if r.returncode:
                return None
            f.seek(0)
            data = f.read(cap+1)
            return data if len(data) <= cap else None
    if run(['-s', oid], 64) != (str(size)+'\n').encode():
        return None
    return run(['blob', oid], size)


def scan(roots, out, *, probe_git=False, max_entries=MAX_ENTRIES, max_read=MAX_READ, seconds=MAX_SECONDS):
    deadline = time.monotonic()+seconds
    seen = read = git_attempts = errors = 0
    matches = {}
    incomplete = False
    root_receipts = []
    visited = set()
    for supplied in roots:
        root = Path(supplied).absolute()
        row = {'root': str(root), 'status': 'PENDING', 'entries_examined': 0}
        root_receipts.append(row)
        # Report every requested root; never silently treat absent roots as empty.
        try:
            info = root.lstat()
            if not stat.S_ISDIR(info.st_mode) or root.resolve(strict=True) != root:
                row['status'] = 'REJECTED_ROOT'
                continue
        except FileNotFoundError:
            row['status'] = 'MISSING'
            continue
        except OSError:
            row['status'] = 'ERROR'
            errors += 1
            continue
        key = (info.st_dev, info.st_ino)
        if key in visited:
            row['status'] = 'DUPLICATE'
            continue
        visited.add(key)
        if incomplete or all(oid in matches for oid in PINS):
            row['status'] = 'NOT_SCANNED_LIMIT_OR_COMPLETE'
            continue
        dev = info.st_dev
        start_seen, start_errors = seen, errors
        stack = [root]
        while stack:
            if seen >= max_entries or time.monotonic() >= deadline:
                incomplete = True
                break
            directory = stack.pop()
            try:
                with os.scandir(directory) as listing:
                    for entry in listing:
                        if seen >= max_entries or time.monotonic() >= deadline:
                            incomplete = True
                            break
                        seen += 1
                        try:
                            info = entry.stat(follow_symlinks=False)
                            if info.st_dev != dev or entry.is_symlink():
                                continue
                            path = Path(entry.path)
                            if stat.S_ISDIR(info.st_mode):
                                if entry.name == '.git':
                                    if probe_git and git_attempts < 16:
                                        for oid, (size, _) in PINS.items():
                                            if oid in matches:
                                                continue
                                            if git_attempts >= 16 or read+size > max_read:
                                                incomplete = True
                                                continue
                                            git_attempts += 1
                                            read += size  # reserve even on failure
                                            try:
                                                raw = git_probe(path, oid, deadline)
                                                if raw is not None and verify(raw, oid):
                                                    matches[oid] = retain(out, oid, raw)
                                            except (OSError, subprocess.SubprocessError, TimeoutError):
                                                errors += 1
                                    continue
                                if entry.name not in {'.cache','.ssh','.config','.local','node_modules'} and path != out:
                                    stack.append(path)
                            elif stat.S_ISREG(info.st_mode):
                                for oid, (size, name) in PINS.items():
                                    if oid in matches or entry.name not in {name, oid} or info.st_size != size:
                                        continue
                                    if read+size > max_read:
                                        incomplete = True
                                        continue
                                    read += size
                                    raw = read_local(path, size)
                                    if raw is not None and verify(raw, oid):
                                        matches[oid] = retain(out, oid, raw)
                        except (OSError, ValueError):
                            errors += 1
            except OSError:
                errors += 1
            if incomplete or all(oid in matches for oid in PINS):
                break
        row['entries_examined'] = seen - start_seen
        row['status'] = ('LIMITED' if incomplete else 'ERROR' if errors > start_errors else
                         'TARGETS_FOUND' if all(oid in matches for oid in PINS) else
                         'SCANNED' if row['entries_examined'] else 'EMPTY')
    scanned = any(r['status'] in {'SCANNED', 'EMPTY', 'TARGETS_FOUND', 'LIMITED'} for r in root_receipts)
    status = ('INCOMPLETE' if incomplete or errors else 'NO_ROOTS_SCANNED' if not scanned else
              'EMPTY_SCOPE' if not seen else 'MATCHES_FOUND' if matches else 'NO_MATCHES_IN_SCANNED_SCOPE')
    return {'status':status, 'roots':root_receipts, 'scope':'local-only; two independently pinned targets', 'entries_examined':seen,
            'reserved_read_bytes':read, 'git_probe_attempts':git_attempts, 'errors':errors,
            'scan_limited':incomplete, 'matches':[{ 'oid':oid,'bytes':PINS[oid][0],
            'state':state,'sha256':hashlib.sha256(read_local(out/oid,PINS[oid][0])).hexdigest()}
            for oid,state in matches.items()], 'public_transfer':'LOCKED','modal_execution':'LOCKED'}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('roots', nargs='+', type=Path)
    ap.add_argument('--git-stores', action='store_true', help='probe .git stores only in fresh offline namespaces')
    args = ap.parse_args()
    out = Path.home() / 'andarium-verified-donor'
    roots = [p.absolute() for p in args.roots]
    receipt = scan(roots, out, probe_git=args.git_stores)
    print(json.dumps(receipt, indent=2))
    if receipt['status'] in {'NO_ROOTS_SCANNED', 'EMPTY_SCOPE', 'INCOMPLETE'}:
        raise SystemExit(2)


if __name__ == '__main__':
    main()
