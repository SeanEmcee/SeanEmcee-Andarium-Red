#!/usr/bin/env python3
"""Offline ZIP donor inspection: bounded input and candidate reads, never extract paths."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import stat
import struct
import time
import zipfile
import zlib

import andarium_offline_donor as donor

MAX_ARCHIVES = 16
MAX_DIRECTORY = 1024**2
MAX_MEMBERS = 4096


class Budget:
    def __init__(self, limit=donor.MAX_READ, seconds=donor.MAX_SECONDS):
        if not 0 < limit <= donor.MAX_READ or not 0 < seconds <= donor.MAX_SECONDS:
            raise ValueError('limits exceed approved scope')
        self.limit = limit
        self.deadline = time.monotonic() + seconds
        self.archive_bytes = self.candidate_bytes = 0

    def charge(self, amount, candidate=False):
        if time.monotonic() >= self.deadline:
            raise TimeoutError('cooperative deadline exceeded')
        if amount < 0 or self.archive_bytes + self.candidate_bytes + amount > self.limit:
            raise ValueError('combined read reservation exceeded')
        if candidate:
            self.candidate_bytes += amount
        else:
            self.archive_bytes += amount


class Reader:
    def __init__(self, raw, size, budget):
        self.raw, self.size, self.budget = raw, size, budget

    def tell(self):
        return self.raw.tell()

    def seek(self, offset, whence=0):
        self.budget.charge(0)
        target = offset + {0: 0, 1: self.tell(), 2: self.size}[whence]
        if not 0 <= target <= self.size:
            raise ValueError('archive seek outside file')
        return self.raw.seek(target)

    def seekable(self):
        return True

    def read(self, n=-1):
        remaining = self.size - self.tell()
        n = remaining if n < 0 else min(n, remaining)
        self.budget.charge(n)
        return self.raw.read(n)


def check_directory(reader):
    reader.seek(max(0, reader.size - 65557))
    start = reader.tell()
    tail = reader.read()
    i = tail.rfind(b'PK\x05\x06')
    if i < 0 or len(tail) - i < 22:
        raise ValueError('missing ZIP directory trailer')
    _, disk, cd_disk, disk_count, count, length, offset, comment = struct.unpack_from('<4s4H2LH', tail, i)
    if (disk or cd_disk or disk_count != count or count > MAX_MEMBERS or
            length > MAX_DIRECTORY or i+22+comment != len(tail) or offset+length != start+i):
        raise ValueError('unsupported or oversized ZIP directory')
    return count


def scan(paths, receipt, out, *, limit=donor.MAX_READ, seconds=donor.MAX_SECONDS):
    pins = donor.load_inventory(receipt)
    paths = list(paths)
    if not 0 < len(paths) <= MAX_ARCHIVES:
        raise ValueError('explicit archive scope required')
    budget = Budget(limit, seconds)
    results, matches = [], {}
    for supplied in paths:
        path = Path(supplied).absolute()
        row = {'archive': str(path), 'status': 'PENDING', 'members': 0, 'candidates': 0}
        results.append(row)
        try:
            if path.suffix.lower() != '.zip' or path.resolve(strict=True) != path:
                raise ValueError('only explicit regular ZIP files without symlinks')
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, 'rb', buffering=0) as raw:
                before = os.fstat(raw.fileno())
                if not stat.S_ISREG(before.st_mode):
                    raise ValueError('not a regular archive')
                reader = Reader(raw, before.st_size, budget)
                count = check_directory(reader)
                with zipfile.ZipFile(reader) as archive:
                    infos = archive.infolist()
                    if len(infos) != count:
                        raise ValueError('ZIP member count differs')
                    row['members'] = count
                    for item in infos:
                        budget.charge(0)
                        mode = (item.external_attr >> 16) & 0xffff
                        name = PurePosixPath(item.filename)
                        if (item.is_dir() or name.is_absolute() or '..' in name.parts or
                                '\\' in item.filename or stat.S_IFMT(mode) not in (0, stat.S_IFREG)):
                            continue
                        ids = [oid for oid, (size, names) in pins.items() if oid not in matches and
                               item.file_size == size and (name.name == oid or name.name in
                               ((names,) if isinstance(names, str) else names) or size >= 1024**2)]
                        if not ids:
                            continue
                        row['candidates'] += 1
                        if item.flag_bits & 1 or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                            raise ValueError('unsupported candidate encoding')
                        budget.charge(item.file_size, candidate=True)
                        with archive.open(item) as member:
                            data = member.read(item.file_size + 1)
                        if len(data) != item.file_size:
                            raise ValueError('member length differs')
                        for oid in ids:
                            if donor.verify(data, oid, pins):
                                now = os.fstat(raw.fileno())
                                identity = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
                                if identity(now) != identity(before):
                                    raise ValueError('archive changed')
                                matches[oid] = {'oid': oid, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest(),
                                                'state': donor.retain(out, oid, data, pins)}
                                break
                now = os.fstat(raw.fileno())
                if (now.st_size, now.st_mtime_ns, now.st_ctime_ns) != (before.st_size, before.st_mtime_ns, before.st_ctime_ns):
                    raise ValueError('archive changed')
            row['status'] = 'SCANNED'
        except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, NotImplementedError, EOFError, struct.error, zlib.error) as exc:
            row.update(status='INCOMPLETE', reason=str(exc))
    return {'status': 'INCOMPLETE' if any(r['status'] != 'SCANNED' for r in results) else
            'MATCHES_FOUND' if matches else 'NO_MATCHES_IN_SCANNED_ARCHIVES',
            'archives': results, 'pinned_objects': len(pins), 'archive_read_reserved': budget.archive_bytes,
            'candidate_read_reserved': budget.candidate_bytes, 'combined_cap': limit,
            'matches': list(matches.values()), 'public_transfer': 'LOCKED', 'modal_execution': 'LOCKED'}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--receipt', type=Path, required=True)
    ap.add_argument('archives', nargs='+', type=Path)
    args = ap.parse_args()
    result = scan(args.archives, args.receipt, Path.home()/'andarium-verified-donor')
    print(json.dumps(result, indent=2))
    if result['status'] == 'INCOMPLETE':
        raise SystemExit(2)


if __name__ == '__main__':
    main()
