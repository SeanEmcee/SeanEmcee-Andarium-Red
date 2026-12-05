"""Offline Gitiles metadata verification; no networking or live admission."""
import base64
import hashlib
import json
import re
from types import MappingProxyType

CAPS = MappingProxyType({'tree': 4194304, 'commit': 65536,
                         'capabilities': 65536, 'sizes': 1048576})
TOTAL = 5373952
REVISION = '9b6c8c6a2f582a9d7817fd8275c8014959c60cc4'
ROOT = 'ea52996a4beaea187e897b10ce36bcb913b92e02'
INVENTORY_SHA = 'ec4bd373f8478dca24f4c2d6eeacfdb74c535d3662b5cab97897c021f642983e'
REPORT_SHA = 'bbf82ba102174a158d71cbf526d520fe887935fef86bbaf2284b662822bebf05'
TARGET = '0018ad1e20f62a4bb426908c9397ee1253954cd5'
TARGET_PATH = 'sysroots/aarch64-unknown-linux-musl/include/bits/ipcstat.h'
MODES = {0o100644: 'blob', 0o100755: 'blob', 0o120000: 'blob', 0o160000: 'commit'}
HEX = re.compile(r'[0-9a-f]{40}\Z')


class BodyBudget:
    """One accepted body per phase, no retry; limits body bytes, not wire bytes.

    An EOF probe can observe one extra rejected byte at a full allowance.
    The trusted reader must honor read(n); no socket or timeout guarantee here.
    """
    def __init__(self):
        self.attempted = set()
        self.counts = {}
        self.failed = False

    def read(self, phase, stream):
        if self.failed or phase not in CAPS or phase in self.attempted:
            raise ValueError('body phase not admitted')
        self.attempted.add(phase)
        self.counts[phase] = 0
        result = bytearray()
        try:
            while True:
                remaining = min(CAPS[phase]-len(result), TOTAL-sum(self.counts.values()))
                n = min(65536, remaining) if remaining else 1
                chunk = stream.read(n)
                if type(chunk) is not bytes or len(chunk) > n or len(chunk) > remaining:
                    raise ValueError('response body exceeds allowance')
                if not chunk:
                    if not result:
                        raise ValueError('empty response')
                    return bytes(result)
                result.extend(chunk)
                self.counts[phase] += len(chunk)
        except BaseException:
            self.failed = True
            raise


def oid(kind, raw):
    return hashlib.sha1(kind.encode()+b' '+str(len(raw)).encode()+b'\0'+raw).hexdigest()


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate JSON key')
        result[key] = value
    return result


def reconstruct(tree_body, commit_body, *, revision=REVISION, root=ROOT):
    """Pure reconstruction; production acceptance is separately pinned below."""
    if not HEX.fullmatch(revision) or not HEX.fullmatch(root):
        raise ValueError('invalid anchor')
    if not 0 < len(commit_body) <= CAPS['commit'] or not 0 < len(tree_body) <= CAPS['tree']:
        raise ValueError('metadata body bounds')
    commit = base64.b64decode(commit_body.strip(), validate=True)
    if oid('commit', commit) != revision or commit.split(b'\n',1)[0] != b'tree '+root.encode():
        raise ValueError('commit anchor differs')
    if not tree_body.startswith(b")]}'\n"):
        raise ValueError('Gitiles JSON prefix missing')
    listing = json.loads(tree_body[5:].decode('utf-8'), object_pairs_hook=unique_fields)
    if type(listing) is not dict or set(listing) != {'id','entries'} or listing['id'] != root:
        raise ValueError('tree response identity differs')
    rows = listing['entries']
    if type(rows) is not list or len(rows) > 7583:
        raise ValueError('entry count outside bound')
    dirs = {(): {}}
    paths = {}
    for row in rows:
        if type(row) is not dict or set(row) != {'mode','type','id','name'}:
            raise ValueError('unexpected metadata fields')
        mode, identity, name = row['mode'], row['id'], row['name']
        if type(mode) is not int or mode not in MODES or MODES[mode] != row['type']:
            raise ValueError('mode/type mismatch')
        if type(identity) is not str or not HEX.fullmatch(identity) or type(name) is not str:
            raise ValueError('invalid entry identity')
        parts = tuple(name.encode('utf-8').split(b'/'))
        if len(parts) > 65 or any(not p or p in (b'.',b'..') or b'\0' in p for p in parts):
            raise ValueError('invalid path')
        for i in range(len(parts)-1):
            parent, child = parts[:i], parts[i]
            node = dirs[parent]
            if child in node and node[child] != (0o40000, None):
                raise ValueError('file/directory collision')
            node[child] = (0o40000, None)
            dirs.setdefault(parts[:i+1], {})
            if len(dirs) > 383:
                raise ValueError('directory count outside bound')
        node = dirs[parts[:-1]]
        if parts[-1] in node:
            raise ValueError('duplicate or conflicting path')
        node[parts[-1]] = (mode, identity)
        if mode != 0o160000:
            paths[name] = (identity, mode)
    hashes = {}
    raw_bytes = len(commit)
    entries = 0
    for prefix in sorted(dirs, key=len, reverse=True):
        node = dirs[prefix]
        entries += len(node)
        ordered = sorted(node, key=lambda n: n+(b'/' if node[n][0]==0o40000 else b'\0'))
        raw = b''.join(format(node[n][0],'o').encode()+b' '+n+b'\0'+bytes.fromhex(
            hashes[prefix+(n,)] if node[n][0]==0o40000 else node[n][1]) for n in ordered)
        raw_bytes += len(raw)
        hashes[prefix] = oid('tree', raw)
    if hashes[()] != root:
        raise ValueError('reconstructed root differs; incomplete or altered tree')
    ids = sorted({v[0] for v in paths.values()})
    return {'ids': ids, 'paths': paths, 'tree_objects': len(dirs), 'entries': entries,
            'tree_bytes': raw_bytes, 'inventory_sha256': hashlib.sha256(('\n'.join(ids)+'\n').encode()).hexdigest()}


def verify_inventory(tree_body, commit_body):
    """Authenticate membership before constructing any object-info request."""
    result = reconstruct(tree_body, commit_body)
    ids = result['ids']
    if (len(ids),result['tree_objects'],result['entries'],result['tree_bytes'],result['inventory_sha256']) != (2490,383,7583,283815,INVENTORY_SHA):
        raise ValueError('historical inventory proof differs')
    if result['paths'].get(TARGET_PATH) not in ((TARGET,0o100644),(TARGET,0o100755)):
        raise ValueError('reference target differs')
    return result


def verify(bodies):
    """Use original object-info parser and exact historical production pins."""
    if set(bodies) != set(CAPS) or any(type(bodies[p]) is not bytes or not 0<len(bodies[p])<=CAPS[p] for p in CAPS):
        raise ValueError('incomplete bounded metadata bodies')
    result = verify_inventory(bodies['tree'], bodies['commit'])
    found, request = verify_sizes(result['ids'], bodies['capabilities'], bodies['sizes'], REPORT_SHA)
    if sum(found.values()) != 1080927065 or max(found.values()) != 64495908 or found[TARGET] != 19:
        raise ValueError('historical size proof differs')
    return result | {'sizes': found, 'request_bytes':len(request), 'report_sha256':REPORT_SHA,
                     'body_bytes':sum(map(len,bodies.values())), 'live_admitted':False}


def verify_sizes(ids, cap_body, raw, expected_sha):
    """Verify exact raw response before accepting original parser results."""
    from modal_object_info import capabilities, size_request, sizes
    if not 0<len(cap_body)<=CAPS['capabilities'] or not 0<len(raw)<=CAPS['sizes']:
        raise ValueError('size metadata body bounds')
    caps = capabilities(cap_body)
    if b'object-info' not in caps:
        raise ValueError('object-info unavailable')
    request = size_request(ids)
    if hashlib.sha256(raw).hexdigest() != expected_sha:
        raise ValueError('historical raw report differs')
    return sizes(raw, ids), request
