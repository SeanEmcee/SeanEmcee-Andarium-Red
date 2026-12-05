"""Research-only, bounded public mirror recovery; never Modal admission."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
from time import monotonic

MIRROR = 'https://api.github.com/repos/halogenOS/android_prebuilts_build-tools/git/blobs/'
TARGET = '0018ad1e20f62a4bb426908c9397ee1253954cd5'
TARGET_SHA = 'd4d0a193a653131def47e5f9e099dc089b1407d8936578def78080a6dce4876d'
RECEIPT_SHA = '7909a97ffe6396d39daec14966ecb086532086b6e1ed08dcbfe2bf8e77cff12d'
BATCH_CAP = 8 * 1024**2
OID = re.compile(r'[0-9a-f]{40}\Z')


def pinned_subset(receipt):
    if type(receipt) is not bytes or len(receipt) != 8298 or hashlib.sha256(receipt).hexdigest() != RECEIPT_SHA:
        raise ValueError('historical receipt differs')
    rows = json.loads(receipt)
    pins = {r['oid']: r['bytes'] for r in rows}
    if len(rows) != 50 or len(pins) != 50 or sum(pins.values()) != 834103418 or TARGET in pins:
        raise ValueError('historical membership differs')
    return pins | {TARGET: 19}


def plan(receipt, ids, *, cap):
    pins = pinned_subset(receipt)
    if type(cap) is not int or not 0 < cap <= BATCH_CAP or type(ids) is not list or not 0 < len(ids) <= 8:
        raise ValueError('batch scope differs')
    if any(type(i) is not str or not OID.fullmatch(i) or i not in pins for i in ids) or len(set(ids)) != len(ids):
        raise ValueError('unproven or duplicate identity')
    if sum(pins[i] for i in ids) > cap:
        raise ValueError('batch payload reservation exceeded')
    return [(i, pins[i]) for i in ids]


def verify(oid, size, raw):
    if type(raw) is not bytes or type(size) is not int or size < 0 or len(raw) != size:
        raise ValueError('exact object length differs')
    if not OID.fullmatch(oid) or hashlib.sha1(b'blob ' + str(size).encode() + b'\0' + raw).hexdigest() != oid:
        raise ValueError('exact Git blob identity differs')
    digest = hashlib.sha256(raw).hexdigest()
    if oid == TARGET and (size != 19 or digest != TARGET_SHA):
        raise ValueError('independent target receipt differs')
    return digest


def acquire(receipt, ids, *, cap, deadline):
    """Return verified bytes only; no writes to a donor, no retry or redirect.

    Payload and controller process bounds are not a hard wire-byte guarantee.
    Call only outside Modal with separately authorized network access.
    """
    jobs = plan(receipt, ids, cap=cap)
    if not 0 < deadline - monotonic() <= 60:
        raise ValueError('absolute deadline outside research scope')
    result = {}
    with tempfile.TemporaryDirectory(prefix='andarium-public-') as tmp:
        for oid, size in jobs:
            left = deadline - monotonic()
            if left <= 0:
                raise TimeoutError('research deadline reached')
            path = Path(tmp) / oid
            args = ['curl', '--disable', '--proto', '=https', '--noproxy', '*', '--retry', '0',
                    '--max-redirs', '0', '--max-time', str(min(left, 20)), '--max-filesize', str(max(1, size)),
                    '--silent', '--show-error', '--fail', '--header', 'Accept: application/vnd.github.raw+json',
                    '--output', str(path), '--write-out', '%{http_code}', MIRROR + oid]
            proc = subprocess.run(args, capture_output=True, timeout=left, check=True,
                                  env={'PATH': '/usr/bin:/bin', 'LANG': 'C'})
            if proc.stdout != b'200' or path.stat().st_size != size:
                raise ValueError('public response status or length differs')
            with path.open('rb') as stream:
                raw = stream.read(size + 1)
            verify(oid, size, raw)
            if monotonic() >= deadline:
                raise TimeoutError('research deadline reached')
            result[oid] = raw
    return result
