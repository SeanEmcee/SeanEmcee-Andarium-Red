"""Nonpromotable research: offline selective Git pack, no provider transport.

Existing checkpoint and read-only inspection reservations remain intact.
Logical bytes, pack bytes and admitted aggregate wire bytes are distinct.
No claim of fresh usage, live egress admission or full upstream availability.
"""
import hashlib
import os
from pathlib import Path
import resource
import struct
import subprocess
import tempfile
from time import monotonic
from modal_compact_topology import CompactCapacity, STORAGE_CEILING, EGRESS_CEILING
from modal_retained_donor_inspection import RESERVATION, live_transport_gate
from modal_upstream_recovery_inventory import inventory, OID_RE, MAX_OBJECT
from modal_offline_repo import Guard, real_directory, object_report

HISTORICAL_LOGICAL=1080927065
INVENTORY_SHA256='ec4bd373f8478dca24f4c2d6eeacfdb74c535d3662b5cab97897c021f642983e'
SIZE_REPORT_SHA256='bbf82ba102174a158d71cbf526d520fe887935fef86bbaf2284b662822bebf05'
TRANSFERS=4

def historical_headroom(capacity):
    # A historical scenario only. Never convert this result into an
    # authority, a fresh dashboard observation or an SDK wire limit.
    capacity.validate()
    storage=STORAGE_CEILING-capacity.storage_used-capacity.outstanding_storage-capacity.storage_reserve-1
    egress=EGRESS_CEILING-capacity.egress_used-capacity.outstanding_egress-capacity.transfer_reserve-RESERVATION-1
    if storage<0 or egress<0:raise ValueError('historical reservations leave no additional headroom')
    return {'storage_bytes':storage,'egress_bytes':egress,'per_pass_envelope_bytes':egress//TRANSFERS,
            'minimum_local_logical_bytes':max(0,HISTORICAL_LOGICAL-EGRESS_CEILING),
            'scope':'historical-scenario-only','live_admitted':False}

def capacity_check(capacity,*,logical_bytes,pack_bytes,pass_envelope_bytes):
    # Count simultaneous staging of the logical and compressed data, and
    # four entire envelopes. Envelope includes framing/metadata; mere pack
    # size is not an aggregate wire proof. No default envelope estimate.
    h=historical_headroom(capacity)
    if any(type(v) is not int or v<0 for v in (logical_bytes,pack_bytes,pass_envelope_bytes)):
        raise ValueError('invalid additional recovery sizes')
    if not 0<pack_bytes<=pass_envelope_bytes or logical_bytes>EGRESS_CEILING:
        raise ValueError('logical or encoded recovery admission exceeded')
    if logical_bytes+pack_bytes>h['storage_bytes'] or pass_envelope_bytes>h['per_pass_envelope_bytes']:
        raise ValueError('additional conservative capacity exceeded')
    return h|{'logical_bytes':logical_bytes,'pack_bytes':pack_bytes,
              'reserved_additional_transfer_bytes':TRANSFERS*pass_envelope_bytes,
              'live_admitted':False}

def selective_pack(local,revision,target,selected,*,deadline,logical_cap,pack_cap,expected_count=None):
    """Create and independently inspect an ephemeral exact blob-only pack.

    Network-isolated executor and external timeout are mandatory. No
    provider mounts, external object download, publication or returned pack.
    The pack limit is a local file limit, not a network limit. No external
    delta dependencies: disable delta compression/reuse and verify every
    object in an empty independent bare repository.
    """
    real_directory(local)
    if (type(logical_cap) is not int or not 0<logical_cap<=EGRESS_CEILING or
        type(pack_cap) is not int or not 32<=pack_cap<=EGRESS_CEILING or
        not isinstance(selected,list) or not selected or len(selected)>2490 or
        selected!=sorted(set(selected)) or any(not OID_RE.fullmatch(x) for x in selected)):
        raise ValueError('invalid selective recovery reservation or membership')
    proof,ids=inventory(local,revision,target,deadline=deadline,expected_count=expected_count)
    if not set(selected).issubset(ids):raise ValueError('selected object outside pinned inventory')
    g=Guard(max(1,min(120,int(deadline-monotonic()))),1)
    g.deadline=min(g.deadline,deadline);g.env['GIT_NO_REPLACE_OBJECTS']='1'
    args=('git','--no-replace-objects')
    found,missing=object_report(g,local,args,selected,allow_missing=True,boundary=local)
    if missing or set(found)!=set(selected):raise ValueError('selected local objects incomplete')
    total=sum(found.values())
    if total>logical_cap or any(n>MAX_OBJECT for n in found.values()):
        raise ValueError('selected logical reservation exceeded')
    # Prove source contents before producing any representation.
    for oid in selected:
        raw=g.git(local,'--no-replace-objects','cat-file','blob',oid,cap=found[oid])
        if len(raw)!=found[oid] or hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()!=oid:
            raise ValueError('selected source blob identity mismatch')
    with tempfile.TemporaryDirectory(prefix='andarium-selective-pack-') as td:
        root=Path(td).resolve();pack=root/'selected.pack';fresh=root/'independent.git'
        # Apply file ceiling in the child before Git writes a byte.
        def limit_file():
            resource.setrlimit(resource.RLIMIT_FSIZE,(pack_cap,pack_cap))
        with pack.open('xb') as f:
            subprocess.run(['git','--no-replace-objects','pack-objects','--stdout',
                            '--window=0','--no-reuse-delta','--no-reuse-object'],
                           cwd=local,env=g.env,input=('\n'.join(selected)+'\n').encode(),
                           stdout=f,stderr=subprocess.DEVNULL,timeout=g.remaining(),check=True,preexec_fn=limit_file)
        count_bytes=pack.stat().st_size
        if not 32<=count_bytes<=pack_cap:raise ValueError('encoded pack reservation exceeded')
        digest=hashlib.sha256()
        checksum=hashlib.sha1()
        with pack.open('rb') as f:
            header=f.read(12)
            if header[:4]!=b'PACK' or struct.unpack('>II',header[4:])!=(2,len(selected)):
                raise ValueError('pack header count or version differs')
            f.seek(0);left=count_bytes-20
            while left:
                g.remaining();block=f.read(min(left,1024**2))
                if not block:raise ValueError('truncated selected pack')
                checksum.update(block);digest.update(block);left-=len(block)
            trailer=f.read(20);digest.update(trailer)
            if trailer!=checksum.digest() or f.read(1):raise ValueError('selected pack checksum differs')
        g.git(root,'init','--bare','--object-format=sha1','--template=',str(fresh))
        # No alternates or external bases in a newly initialized store.
        with pack.open('rb') as f:
            subprocess.run(['git','index-pack','--strict','--stdin'],cwd=fresh,env=g.env,stdin=f,
                           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=g.remaining(),check=True)
        checked,absent=object_report(g,fresh,args,selected,allow_missing=True,boundary=fresh)
        if absent or checked!=found:raise ValueError('independent pack membership/size differs')
        for oid in selected:
            raw=g.git(fresh,'--no-replace-objects','cat-file','blob',oid,cap=found[oid])
            if len(raw)!=found[oid] or hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()!=oid:
                raise ValueError('independent pack blob identity differs')
        g.remaining()
        return {'selected_objects':len(selected),'pinned_objects':len(ids),'logical_bytes':total,
                'pack_bytes':count_bytes,'pack_sha256':digest.hexdigest(),
                'selected_inventory_sha256':hashlib.sha256(('\n'.join(selected)+'\n').encode()).hexdigest(),
                'complete_inventory':selected==ids,'scope':'ephemeral-local-fixture-or-existing-objects-only',
                'provider_verified':False,'live_admitted':False}
