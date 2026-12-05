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
RECEIPT_SHA256 = "7909a97ffe6396d39daec14966ecb086532086b6e1ed08dcbfe2bf8e77cff12d"


def load_inventory(path):
    raw = read_local(path, 8298)
    if raw is None or hashlib.sha256(raw).hexdigest() != RECEIPT_SHA256:
        raise ValueError("historical inventory receipt differs")
    rows = json.loads(raw)
    pins = {r["oid"]: (r["bytes"], tuple(sorted({Path(a["path"]).name for a in r["paths"]}))) for r in rows}
    if len(rows) != 50 or len(pins) != 50 or sum(v[0] for v in pins.values()) != 834103418 or REFERENCE in pins:
        raise ValueError("historical inventory membership differs")
    pins[REFERENCE] = PINS[REFERENCE]
    return pins


def verify(raw, oid, pins=PINS):
    size, _ = pins[oid]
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


def retain(out, oid, raw, pins=PINS):
    if not verify(raw, oid, pins):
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
        if stored is None or not verify(stored, oid, pins) or stored != raw:
            raise ValueError('retained content mismatch')
        return state
    finally:
        os.unlink(tmp)


def git_query(store, args, cap, deadline, request=None):
    """Bounded subprocess output; isolate every invocation from the network."""
    env = {'PATH': '/usr/bin:/bin', 'LANG': 'C', 'HOME': '/nonexistent',
           'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': '/dev/null',
           'GIT_NO_LAZY_FETCH': '1', 'GIT_NO_REPLACE_OBJECTS': '1',
           'GIT_ALLOW_PROTOCOL': '', 'GIT_TERMINAL_PROMPT': '0'}
    base = ['/usr/bin/unshare', '--user', '--map-root-user', '--net', '--',
            '/usr/bin/git', '--no-replace-objects', '--git-dir='+str(store), 'cat-file']
    left = min(8, deadline-time.monotonic())
    if left <= 0:
        raise TimeoutError('scan deadline')
    import resource
    def limit():
        resource.setrlimit(resource.RLIMIT_FSIZE, (cap, cap))
    with tempfile.TemporaryFile() as f:
        kwargs = {'input': request} if request is not None else {'stdin': subprocess.DEVNULL}
        r = subprocess.run(base+args, env=env, stdout=f, stderr=subprocess.DEVNULL,
                           timeout=left, preexec_fn=limit, **kwargs)
        if r.returncode:
            raise ValueError('isolated Git probe failed')
        f.seek(0)
        data = f.read(cap+1)
        if len(data) > cap:
            raise ValueError('Git response exceeds bound')
        return data


def git_inventory(store, pins, deadline):
    ids = sorted(pins)
    request = ('\n'.join(ids)+'\n').encode('ascii')
    raw = git_query(store, ['--batch-check=%(objectname) %(objecttype) %(objectsize)'],
                    80*len(ids), deadline, request)
    lines = raw.splitlines()
    if len(lines) != len(ids) or not raw.endswith(b'\n'):
        raise ValueError('incomplete Git inventory response')
    present = []
    for oid, line in zip(ids, lines):
        if line == (oid+' missing').encode('ascii'):
            continue
        if line != (oid+' blob '+str(pins[oid][0])).encode('ascii'):
            raise ValueError('Git identity/type/size mismatch')
        present.append(oid)
    return present


def git_probe(store, oid, deadline, pins=PINS):
    size, _ = pins[oid]
    return git_query(store, ['blob', oid], size, deadline)


def scan(roots, out, *, probe_git=False, max_entries=MAX_ENTRIES, max_read=MAX_READ, seconds=MAX_SECONDS, pins=PINS, match_size=False):
    if not (0 < max_entries <= MAX_ENTRIES and 0 <= max_read <= MAX_READ and 0 < seconds <= MAX_SECONDS):
        raise ValueError("scan limits exceed approved scope")
    deadline = time.monotonic()+seconds
    seen = read = git_attempts = errors = 0
    matches = {}
    incomplete = False
    stop = False
    inventory_attempts = candidates = 0
    deferred = set()
    git_present = set()
    index = {}
    for oid, (size, names) in pins.items():
        index.setdefault(size, []).append((oid, (names,) if isinstance(names, str) else names))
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
        if stop or all(oid in matches for oid in pins):
            row['status'] = 'NOT_SCANNED_LIMIT_OR_COMPLETE'
            continue
        dev = info.st_dev
        start_seen, start_errors = seen, errors
        start_deferred = len(deferred)
        stack = [root]
        while stack:
            if seen >= max_entries or time.monotonic() >= deadline:
                incomplete = stop = True
                break
            directory = stack.pop()
            try:
                with os.scandir(directory) as listing:
                    for entry in listing:
                        if seen >= max_entries or time.monotonic() >= deadline:
                            incomplete = stop = True
                            break
                        seen += 1
                        try:
                            info = entry.stat(follow_symlinks=False)
                            if info.st_dev != dev or entry.is_symlink():
                                continue
                            path = Path(entry.path)
                            if stat.S_ISDIR(info.st_mode):
                                if entry.name == '.git':
                                    if probe_git:
                                        if inventory_attempts >= 16:
                                            incomplete = True
                                        else:
                                            inventory_attempts += 1
                                            try:
                                                present = git_inventory(path, pins, deadline)
                                                git_present.update(present)
                                                for oid in sorted(present, key=lambda x: pins[x][0]):
                                                    if oid in matches:
                                                        continue
                                                    size = pins[oid][0]
                                                    if git_attempts >= 16 or read+size > max_read:
                                                        incomplete = True
                                                        deferred.add(oid)
                                                        continue
                                                    git_attempts += 1
                                                    read += size
                                                    raw = git_probe(path, oid, deadline, pins)
                                                    if not verify(raw, oid, pins):
                                                        raise ValueError('Git content identity differs')
                                                    matches[oid] = retain(out, oid, raw, pins)
                                            except (OSError, ValueError, subprocess.SubprocessError, TimeoutError):
                                                errors += 1
                                    continue
                                if entry.name not in {'.cache','.ssh','.config','.local','node_modules'} and path != out:
                                    stack.append(path)
                            elif stat.S_ISREG(info.st_mode):
                                size = info.st_size
                                eligible = [oid for oid, names in index.get(size, ())
                                            if oid not in matches and (entry.name in names or entry.name == oid
                                                or (match_size and size >= 1024**2))]
                                if not eligible:
                                    continue
                                candidates += 1
                                if read+size > max_read:
                                    incomplete = True
                                    deferred.update(eligible)
                                    continue
                                read += size
                                raw = read_local(path, size)
                                if raw is not None:
                                    for oid in eligible:
                                        if verify(raw, oid, pins):
                                            matches[oid] = retain(out, oid, raw, pins)
                                            break
                        except (OSError, ValueError):
                            errors += 1
            except OSError:
                errors += 1
            if stop or all(oid in matches for oid in pins):
                break
        row['entries_examined'] = seen - start_seen
        row['status'] = ('LIMITED' if stop or len(deferred) > start_deferred else 'ERROR' if errors > start_errors else
                         'TARGETS_FOUND' if all(oid in matches for oid in pins) else
                         'SCANNED' if row['entries_examined'] else 'EMPTY')
    scanned = any(r['status'] in {'SCANNED', 'EMPTY', 'TARGETS_FOUND', 'LIMITED'} for r in root_receipts)
    status = ('INCOMPLETE' if incomplete or errors else 'NO_ROOTS_SCANNED' if not scanned else
              'EMPTY_SCOPE' if not seen else 'MATCHES_FOUND' if matches else 'NO_MATCHES_IN_SCANNED_SCOPE')
    return {'status':status, 'roots':root_receipts, 'scope':f'local-only; {len(pins)} independently pinned targets', 'entries_examined':seen,
            'reserved_read_bytes':read, 'git_probe_attempts':git_attempts, 'git_inventory_attempts':inventory_attempts,
            'candidate_files':candidates, 'git_metadata_present':sorted(git_present),
            'deferred_candidates':sorted(deferred-set(matches)),
            'pins_larger_than_reservation':sorted(oid for oid,v in pins.items() if v[0]>max_read),
            'pinned_objects':len(pins), 'errors':errors,
            'scan_limited':incomplete, 'matches':[{ 'oid':oid,'bytes':pins[oid][0],
            'state':state,'sha256':hashlib.sha256(read_local(out/oid,pins[oid][0])).hexdigest()}
            for oid,state in matches.items()], 'public_transfer':'LOCKED','modal_execution':'LOCKED'}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('roots', nargs='+', type=Path)
    ap.add_argument('--git-stores', action='store_true', help='probe .git stores only in fresh offline namespaces')
    ap.add_argument('--receipt', type=Path, help='exact authenticated 8298-byte historical receipt')
    ap.add_argument('--match-size', action='store_true', help='also check renamed pinned-size files >= 1 MiB in selected roots')
    args = ap.parse_args()
    pins = load_inventory(args.receipt) if args.receipt else PINS
    out = Path.home() / 'andarium-verified-donor'
    roots = [p.absolute() for p in args.roots]
    receipt = scan(roots, out, probe_git=args.git_stores, pins=pins, match_size=args.match_size)
    print(json.dumps(receipt, indent=2))
    if receipt['status'] in {'NO_ROOTS_SCANNED', 'EMPTY_SCOPE', 'INCOMPLETE'}:
        raise SystemExit(2)


if __name__ == '__main__':
    main()
