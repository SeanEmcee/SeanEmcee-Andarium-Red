"""Offline research only. No launcher, provider calls, extraction or writes to donors."""
import hashlib
import json
import os
import re
import stat
import tarfile
from contextlib import contextmanager
from pathlib import Path
from time import monotonic

ARCHIVES = {'pack-001.tar.zst':168630174,'pack-002.tar.zst':392047108,'repo-control.tar.zst':17491881}
RECEIPT_CAP = 256*1024
SCAN_CAP = 4*1024**3  # proposed local decoded-byte cap, not provider accounting
ENTRY_CAP = 300000
CHUNK = 65536
OID = re.compile(r'[0-9a-f]{40}\Z')

class Limit(Exception):
    pass

def tick(deadline):
    if monotonic() >= deadline:
        raise Limit('deadline')

def path_parts(name):
    if name.startswith('./'): name=name[2:]
    name=name.rstrip('/')
    if not name or len(name)>4096 or any(p in ('','.','..') for p in name.split('/')) or '\\' in name or '\0' in name:
        raise ValueError('unsafe tar path')
    return name

def validate_expected(expected, paths):
    if not 0<len(expected)<=2490 or any(not OID.fullmatch(k) or type(v) is not int or not 0<=v<=64*1024**2 for k,v in expected.items()):
        raise ValueError('invalid pinned inventory')
    if not 0<len(paths)<=7583 or any(path_parts(p)!=p or oid not in expected or mode not in ('100644','100755','120000') for p,(oid,mode) in paths.items()):
        raise ValueError('invalid pinned path map')
    if set(expected)!={oid for oid,_ in paths.values()}:
        raise ValueError('incomplete pinned path map')

def scan_tar(stream,expected,paths,*,deadline,decoded_cap=SCAN_CAP,entry_cap=ENTRY_CAP):
    """Accept plain ustar/GNU short headers; reject unsupported extensions.

    Paths are exact archive-relative names derived outside the donor. No
    extraction, symlink following, hardlink resolution or delta import.
    Partial receipts credit only fully read and identity-matched blobs.
    """
    validate_expected(expected,paths)
    if type(decoded_cap) is not int or not 0<decoded_cap<=SCAN_CAP or type(entry_cap) is not int or not 0<entry_cap<=ENTRY_CAP:
        raise ValueError('invalid scan bounds')
    used=entries=0; verified=set(); seen=set(); status='partial'; reason=None
    def read(n):
        nonlocal used
        tick(deadline)
        if n>decoded_cap-used: raise Limit('decoded-cap')
        data=stream.read(n)
        if not isinstance(data,bytes) or len(data)>n: raise ValueError('invalid stream read')
        used+=len(data); tick(deadline)
        return data
    def exact(n):
        data=read(n)
        if len(data)!=n: raise ValueError('truncated tar')
        return data
    try:
        while True:
            header=exact(512)
            if header==bytes(512):
                if exact(512)!=bytes(512): raise ValueError('invalid tar end')
                while True:
                    # EOF probe is charged conservatively; cap exhaustion is partial.
                    tail=read(min(CHUNK,max(1,decoded_cap-used)))
                    if not tail: break
                    if any(tail): raise ValueError('nonzero trailing tar data')
                status='complete'; break
            entries+=1
            if entries>entry_cap: raise Limit('entry-cap')
            info=tarfile.TarInfo.frombuf(header,'utf-8','strict')
            if info.type not in (tarfile.REGTYPE,tarfile.AREGTYPE,tarfile.DIRTYPE,tarfile.SYMTYPE,tarfile.LNKTYPE):
                raise ValueError('unsupported tar extension or special entry')
            if info.name in ('.','./') and info.isdir() and info.size==0: continue
            name=path_parts(info.name)
            if info.size<0 or (not info.isfile() and info.size!=0): raise ValueError('invalid tar size')
            target=paths.get(name)
            digest=None
            if target:
                if name in seen: raise ValueError('duplicate target path')
                seen.add(name)
                oid,mode=target; size=expected[oid]
                if mode=='120000':
                    if not info.issym(): raise ValueError('pinned symlink type mismatch')
                    raw=info.linkname.encode('utf-8')
                    if len(raw)!=size or hashlib.sha1(b'blob '+str(size).encode()+b'\0'+raw).hexdigest()!=oid: raise ValueError('pinned symlink hash mismatch')
                    verified.add(oid)
                else:
                    if not info.isfile() or info.size!=size: raise ValueError('pinned regular size/type mismatch')
                    digest=hashlib.sha1(b'blob '+str(size).encode()+b'\0')
            left=info.size
            while left:
                chunk=exact(min(CHUNK,left));left-=len(chunk)
                if digest is not None: digest.update(chunk)
            if digest is not None:
                if digest.hexdigest()!=oid: raise ValueError('pinned blob hash mismatch')
                verified.add(oid)
            pad=(-info.size)%512
            if pad and any(exact(pad)): raise ValueError('nonzero tar padding')
    except Limit as exc:
        reason=str(exc)
    return {'status':status,'reason':reason,'decoded_bytes':used,'entries':min(entries,entry_cap),'verified':sorted(verified)}

@contextmanager
def confined_archive(root,name,expected_size):
    from modal_changed_layer import readonly_mount,descriptor_mount_id
    if name not in ARCHIVES or expected_size!=ARCHIVES[name]: raise ValueError('archive scope differs')
    before=readonly_mount(root)
    flags=os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC
    rootfd=os.open(root,flags|os.O_DIRECTORY)
    try:
        mid=descriptor_mount_id(rootfd)
        def check(fd):
            if descriptor_mount_id(fd)!=mid or not os.fstatvfs(fd).f_flag & os.ST_RDONLY: raise ValueError('descriptor mount differs')
        if mid!=before[0]: raise ValueError('root mount drift')
        check(rootfd)
        directory=os.open('android17-source-packs',flags|os.O_DIRECTORY,dir_fd=rootfd)
        try:
            check(directory)
            fd=os.open(name,flags|os.O_NONBLOCK,dir_fd=directory)
            with os.fdopen(fd,'rb',buffering=0) as f:
                check(fd); initial=os.fstat(fd)
                if not stat.S_ISREG(initial.st_mode) or initial.st_size!=expected_size: raise ValueError('archive size/type differs')
                yield f
                check(fd)
                end=os.fstat(fd)
                if (initial.st_dev,initial.st_ino,initial.st_size,initial.st_mtime_ns,initial.st_ctime_ns)!=(end.st_dev,end.st_ino,end.st_size,end.st_mtime_ns,end.st_ctime_ns) or readonly_mount(root)!=before: raise ValueError('archive identity changed')
        finally: os.close(directory)
    finally: os.close(rootfd)

def scan_zstd(f,expected_size,expected,paths,*,deadline,decoded_cap=SCAN_CAP,entry_cap=ENTRY_CAP):
    """Single bounded in-place read; full seal only after complete decoding."""
    from modal_archive_single_pass import SinglePass
    if type(expected_size) is not int or not 0<expected_size<=max(ARCHIVES.values()): raise ValueError('compressed size cap')
    reader=SinglePass(f,expected_size,lambda:tick(deadline))
    try:
        result=scan_tar(reader,expected,paths,deadline=deadline,decoded_cap=decoded_cap,entry_cap=entry_cap)
        reader.stable()
        complete=result['status']=='complete'
        if complete and (reader.count!=expected_size or reader.ret!=0 or reader.input.pos!=reader.input.size or reader.decoded!=result['decoded_bytes']):
            raise ValueError('incomplete compressed stream at tar completion')
        if reader.decoded>decoded_cap:raise ValueError('decoded bound exceeded')
        digest=reader.digest.hexdigest()
        return result|{'decoded_bytes':reader.decoded,'compressed_size':expected_size,'compressed_bytes':reader.count,
                       'compressed_prefix_sha256':digest,'observed_archive_sha256':digest if complete else None,
                       'producer_seal_verified':False}
    finally:reader.close()

def compact_receipt(expected,results):
    if not 0<len(expected)<=2490 or any(not OID.fullmatch(k) or type(v) is not int or not 0<=v<=64*1024**2 for k,v in expected.items()): raise ValueError('invalid receipt inventory')
    if not isinstance(results,dict) or set(results)-set(ARCHIVES)-{'snapshot-checkout'}: raise ValueError('unknown receipt source')
    ids=sorted(expected); union=set(); rows={}
    for source,result in sorted(results.items()):
        status=result['status']; verified=result['verified']
        if status not in ('complete','partial') or verified!=sorted(set(verified)) or not set(verified)<=set(ids): raise ValueError('invalid source membership')
        union.update(verified)
        bits=bytearray((len(ids)+7)//8)
        for i,oid in enumerate(ids):
            if oid in verified: bits[i//8]|=1<<(i%8)
        rows[source]={'status':status,'bitmap':bits.hex(),'objects':len(verified),'logical_bytes':sum(expected[x] for x in verified)}
        if source in ARCHIVES:
            seal=result['observed_archive_sha256']; prefix=result['compressed_prefix_sha256']; count=result['compressed_bytes']
            if (not isinstance(prefix,str) or not re.fullmatch(r'[0-9a-f]{64}',prefix) or type(count) is not int or not 0<=count<=ARCHIVES[source]
                or result['compressed_size']!=ARCHIVES[source] or result['producer_seal_verified'] is not False
                or (status=='complete' and (count!=ARCHIVES[source] or seal!=prefix or result['reason'] is not None))
                or (status=='partial' and (seal is not None or result['reason'] not in ('deadline','decoded-cap','entry-cap')))):
                raise ValueError('archive receipt scope differs')
            if type(result['decoded_bytes']) is not int or not 0<=result['decoded_bytes']<=SCAN_CAP or type(result['entries']) is not int or not 0<=result['entries']<=ENTRY_CAP:
                raise ValueError('archive receipt counters differ')
            rows[source].update({k:result[k] for k in ('observed_archive_sha256','compressed_prefix_sha256','compressed_size','compressed_bytes','producer_seal_verified','decoded_bytes','entries','reason')})
        else:
            charged=result['charged_logical_bytes']
            if status!='partial' or type(charged) is not int or not rows[source]['logical_bytes']<=charged<=1024**3:raise ValueError('snapshot receipt scope differs')
            rows[source]['charged_logical_bytes']=charged
    sums={k:sum(row.get(k,0) for row in rows.values()) for k in ('compressed_bytes','decoded_bytes','entries','charged_logical_bytes')}
    if sums['compressed_bytes']>sum(ARCHIVES.values()) or sums['decoded_bytes']>SCAN_CAP or sums['entries']>ENTRY_CAP:
        raise ValueError('aggregate archive receipt counters exceed bounds')
    body={'schema':2,'inventory_sha256':hashlib.sha256(('\n'.join(ids)+'\n').encode()).hexdigest(),'sources':rows,'archive_compressed_bytes':sums['compressed_bytes'],'archive_decoded_bytes':sums['decoded_bytes'],'archive_entries':sums['entries'],'snapshot_charged_logical_bytes':sums['charged_logical_bytes'],'verified_objects':len(union),'verified_logical_bytes':sum(expected[x] for x in union),'unverified_objects':len(ids)-len(union),'provider_verified':False,'live_admitted':False}
    raw=(json.dumps(body,sort_keys=True,separators=(',',':'))+'\n').encode()
    if len(raw)>RECEIPT_CAP: raise ValueError('receipt size cap')
    return raw

def validate_receipt(raw,expected,results):
    if type(raw) is not bytes or len(raw)>RECEIPT_CAP or raw!=compact_receipt(expected,results): raise ValueError('receipt differs from exact local evidence')
    return json.loads(raw)


def pinned_path_map(local,ids,report,*,deadline):
    """Reuse the independent tree and exact prior size receipt; never donor pins."""
    from modal_upstream_coverage import exact_report
    from modal_upstream_recovery_inventory import inventory
    from modal_retained_donor_target import REVISION, OID as TARGET, EXACT_TREE_PROOF, EXPECTED_BLOBS
    from modal_offline_repo import Guard
    from contextlib import closing
    expected=exact_report(ids,report)
    proof,actual=inventory(local,REVISION,TARGET,deadline=deadline,expected_count=EXPECTED_BLOBS)
    if proof!=EXACT_TREE_PROOF or actual!=ids: raise ValueError('independent pinned inventory differs')
    g=Guard(max(1,min(20,int(deadline-monotonic()))),1);g.deadline=min(g.deadline,deadline)
    g.env['GIT_NO_REPLACE_OBJECTS']='1'; paths={}
    with closing(g.tree_records(local,'git','--no-replace-objects','ls-tree','-r','-z','--full-tree',REVISION)) as rows:
        for row in rows:
            meta,sep,name=row.partition(b'\t');fields=meta.split(b' ')
            if not sep or len(fields)!=3: raise ValueError('malformed pinned tree row')
            if fields[1]==b'commit': continue
            if fields[1]!=b'blob': raise ValueError('unexpected pinned entry')
            path=name.decode('utf-8'); oid=fields[2].decode('ascii');mode=fields[0].decode('ascii')
            if path in paths or len(paths)>=7583: raise ValueError('pinned path bound')
            paths[path]=(oid,mode)
    validate_expected(expected,paths)
    return expected,paths


def snapshot_checkout(root,expected,paths,*,deadline,read_cap):
    """Regular-file content only; no claims about unexamined Git pack contents."""
    from modal_changed_layer import readonly_mount
    from modal_offline_repo import Guard,pinned_donor_file
    validate_expected(expected,paths)
    if type(read_cap) is not int or not 0<=read_cap<=1024**3: raise ValueError('snapshot read cap')
    before=readonly_mount(root)
    g=Guard(max(1,min(120,int(deadline-monotonic()))),1);g.deadline=min(g.deadline,deadline)
    used=0;verified=set();status='partial'
    try:
        for path,(oid,mode) in sorted(paths.items()):
            tick(deadline)
            if oid in verified or mode=='120000' or expected[oid]>read_cap-used: continue
            used+=expected[oid]
            try:
                pinned_donor_file(g,root/'prebuilts/build-tools',tuple(path.split('/')),oid,donor_root=root,expected_size=expected[oid])
            except FileNotFoundError: continue
            verified.add(oid)
    except (Limit,TimeoutError): pass
    if readonly_mount(root)!=before: raise ValueError('snapshot mount changed')
    # Deliberately partial: Git objects and symlink representations unexamined.
    return {'status':status,'verified':sorted(verified),'charged_logical_bytes':used}


def scan_existing_archives(root,expected,paths,layouts,*,deadline,compressed_cap):
    """One bounded scan of explicitly reviewed layouts; no provider launcher.

    Aggregate limits include all archives. A missing layout is unexamined.
    Caller must enforce process/network isolation and the external 300s cap.
    A single compressed pass reads at most 578,169,163 input bytes across
    all three archives. These are not authorized provider traffic.
    """
    validate_expected(expected,paths)
    if not isinstance(layouts,dict) or not layouts or set(layouts)-set(ARCHIVES): raise ValueError('archive layout scope differs')
    if any(v not in ('','aosp17') for v in layouts.values()) or not 0<deadline-monotonic()<=240: raise ValueError('archive layout or local deadline differs')
    if type(compressed_cap) is not int or not 0<=compressed_cap<=sum(ARCHIVES.values()):raise ValueError('aggregate compressed cap differs')
    remaining_compressed=compressed_cap;remaining_bytes=SCAN_CAP;remaining_entries=ENTRY_CAP;results={}
    for name in ARCHIVES:
        if name not in layouts or remaining_bytes<=0 or remaining_entries<=0 or monotonic()>=deadline: continue
        if ARCHIVES[name]>remaining_compressed:break # pre-admit the full file, no read on rejection
        prefix=(layouts[name]+'/' if layouts[name] else '')+'prebuilts/build-tools/'
        mapped={prefix+p:v for p,v in paths.items()}
        with confined_archive(root,name,ARCHIVES[name]) as f:
            result=scan_zstd(f,ARCHIVES[name],expected,mapped,deadline=deadline,decoded_cap=remaining_bytes,entry_cap=remaining_entries)
        remaining_compressed-=result['compressed_bytes']
        results[name]=result;remaining_bytes-=result['decoded_bytes'];remaining_entries-=result['entries']
        if result['status']!='complete':break
    return results
