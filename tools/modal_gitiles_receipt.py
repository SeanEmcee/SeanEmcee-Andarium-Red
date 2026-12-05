"""Offline durable metadata receipt; no new acquisition or live authority."""
import hashlib
import json
import os
from pathlib import Path
import stat
import struct
import tempfile
from time import monotonic

from modal_gitiles_acquisition import PHASES, REQUEST_CAP, HTTP_RESPONSE_CAP, TLS_RECORD_CAP, request
from modal_gitiles_metadata import CAPS, TOTAL, REVISION, ROOT, INVENTORY_SHA, REPORT_SHA, verify, unique_fields

MAGIC = b'ANDMETA1'
BODY_CAP = len(MAGIC)+4*len(PHASES)+TOTAL
MARKER_CAP = 4096


def encode(bodies):
    if set(bodies) != set(PHASES) or any(type(bodies[p]) is not bytes or not 0<len(bodies[p])<=CAPS[p] for p in PHASES):
        raise ValueError('incomplete bounded metadata bodies')
    return MAGIC+b''.join(struct.pack('>I',len(bodies[p]))+bodies[p] for p in PHASES)


def decode(raw):
    if type(raw) is not bytes or len(raw)>BODY_CAP or not raw.startswith(MAGIC):
        raise ValueError('invalid body bundle')
    pos=len(MAGIC); bodies={}
    for p in PHASES:
        if len(raw)-pos<4:
            raise ValueError('truncated body length')
        n=struct.unpack_from('>I',raw,pos)[0]; pos+=4
        if not 0<n<=CAPS[p] or n>len(raw)-pos:
            raise ValueError('invalid body length')
        bodies[p]=raw[pos:pos+n]; pos+=n
    if pos!=len(raw):
        raise ValueError('trailing bundle bytes')
    return bodies


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def read_bounded(path, cap):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    with os.fdopen(fd,'rb') as f:
        before=os.fstat(f.fileno())
        if not stat.S_ISREG(before.st_mode) or not 0<before.st_size<=cap:
            raise ValueError('invalid receipt file')
        raw=f.read(cap+1)
        after=os.fstat(f.fileno())
        identity=lambda s:(s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
        if len(raw)!=before.st_size or identity(before)!=identity(after):
            raise ValueError('receipt file changed')
        return raw


def read_json(path):
    raw=read_bounded(path,MARKER_CAP)
    return raw,json.loads(raw,object_pairs_hook=unique_fields)


def atomic(path, raw, end=None):
    """No overwrite; fsync data before link, fsync directory afterward."""
    path=Path(path)
    fd,tmp=tempfile.mkstemp(prefix='.pending-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(raw); f.flush(); os.fchmod(f.fileno(),0o400); os.fsync(f.fileno())
        if end is not None and monotonic()>=end:
            raise TimeoutError('receipt publication deadline')
        os.link(tmp,path)
        d=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
        try: os.fsync(d)
        finally: os.close(d)
    finally:
        os.unlink(tmp)


def intent_bytes(root):
    raw,i=read_json(root/'intent.json')
    expected={'revision':REVISION,'root':ROOT,'inventory_sha256':INVENTORY_SHA,
              'report_sha256':REPORT_SHA,'body_reservation':TOTAL,'scope':'offline-fixture'}
    if type(i) is not dict or set(i)!=set(expected)|{'end'} or any(i[k]!=v for k,v in expected.items()) or type(i['end']) not in (int,float) or not 0<i['end']<float('inf'):
        raise ValueError('receipt intent differs')
    return raw,i


def validate(raw, report):
    bodies=decode(raw)
    if report['state']!='verified' or report['error_type'] is not None or report['live_admitted'] is not False or report['public_transport_qualified'] is not False:
        raise ValueError('receipt state differs')
    c=report['counters']
    keys={'attempts','accepted_bodies','http_sent','http_received','tls_sent','tls_received'}
    counts={p:len(bodies[p]) for p in PHASES}
    if type(c) is not dict or set(c)!=keys or c['attempts']!=list(PHASES) or c['accepted_bodies']!=counts or any(type(n) is not int for n in c['accepted_bodies'].values()):
        raise ValueError('receipt phase accounting differs')
    numbers=['http_sent','http_received','tls_sent','tls_received']
    if any(type(c[k]) is not int or c[k]<0 for k in numbers):
        raise ValueError('invalid receipt counters')
    expected_request=sum(len(request(p,b'x'*122051 if p=='sizes' else b'')) for p in PHASES)
    if c['http_sent']!=expected_request or not sum(counts.values())<=c['http_received']<=HTTP_RESPONSE_CAP or c['tls_sent']+c['tls_received']>TLS_RECORD_CAP:
        raise ValueError('receipt accounting outside bounds')
    if (c['tls_sent'] or c['tls_received']) and (c['tls_sent']<c['http_sent'] or c['tls_received']<c['http_received']):
        raise ValueError('receipt TLS accounting differs')
    # Unchanged production-pin verifier, not worker-reported success.
    return verify(bodies)


def publish(root,raw,report,end):
    """Parent validates worker bytes, publishes data then acceptance marker.

    A crash before marker publication leaves an incomplete, consumed attempt.
    Recovery is read-only; it never publishes missing records or resumes I/O.
    Trusted local journal, not authenticated storage or a hard fsync deadline.
    """
    root=Path(root); intent,i=intent_bytes(root)
    if end!=i['end'] or (root/'result.json').exists():
        raise ValueError('receipt publication not admitted')
    validate(raw,report)
    atomic(root/'bodies.bin',raw,end)
    observed=read_bounded(root/'bodies.bin',BODY_CAP)
    if observed!=raw:
        raise ValueError('receipt readback differs')
    marker=report|{'body_sha256':digest(observed),'intent_sha256':digest(intent)}
    validate(observed,marker)
    atomic(root/'result.json',json.dumps(marker,sort_keys=True).encode(),end)
    return marker


def recover(root):
    """Revalidate exact published bodies; do not trust marker alone."""
    root=Path(root); intent,_=intent_bytes(root)
    _,report=read_json(root/'result.json')
    if type(report) is not dict or set(report)!={'state','counters','error_type','live_admitted','public_transport_qualified','body_sha256','intent_sha256'}:
        raise ValueError('incomplete receipt marker')
    raw=read_bounded(root/'bodies.bin',BODY_CAP)
    if report['intent_sha256']!=digest(intent) or report['body_sha256']!=digest(raw):
        raise ValueError('receipt seal differs')
    return decode(raw),validate(raw,report)
