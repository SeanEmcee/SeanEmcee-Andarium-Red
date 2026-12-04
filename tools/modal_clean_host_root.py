"""Exact clean Debian OCI root acquisition and bounded optional direct ingress.

No image builds, provider VM creation, package installation or duplicate
dependency delivery. The public OCI digest chain is the source of truth.
A fresh owner gate is mandatory for the distinct root-only provider write.
"""
import argparse
from decimal import Decimal
import gzip
import hashlib
import importlib.metadata
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import tarfile
from time import monotonic
import urllib.request

from modal_dependency_ingress import owner_gate, encode, TOTAL_CAP
from modal_existing_input_evidence import read_bounded
from modal_offline_kernel import sha_file
from modal_offline_repo import Guard, real_directory
from modal_retained_prepare import verify_receipts, ROOT, SEAL
from modal_vm_qualification import inspect_provider, VOLUME

BASE='sha256:1d04200c2ece1d4d75a2a6f8e11ebce7d86a2ae28b34bb2c9cbb3ee9f4953e75'
BASELINE='f88974b53f49cb4a4d28789f5ae05a3cee990a3a8eab6eec11507ba9b4db094b'
REGISTRY='https://registry-1.docker.io/v2/library/debian/'
PREFIX='andarium-offline-inputs/v1/20261204-debian-root-once/'
META=1024**2
COMPRESSED=128*1024**2
EXPANDED=512*1024**2
HEX=re.compile(r'sha256:[0-9a-f]{64}')
ACCEPT=', '.join(('application/vnd.oci.image.index.v1+json',
                  'application/vnd.docker.distribution.manifest.list.v2+json',
                  'application/vnd.oci.image.manifest.v1+json',
                  'application/vnd.docker.distribution.manifest.v2+json'))


def digest(data):
    return 'sha256:'+hashlib.sha256(data).hexdigest()


def bounded_read(path,cap,guard):
    n,h=sha_file(path,cap,guard)
    raw=path.read_bytes()
    if len(raw)!=n or hashlib.sha256(raw).hexdigest()!=h:
        raise ValueError('OCI metadata changed during read')
    return raw


def descriptor(d,cap):
    if (not isinstance(d,dict) or not HEX.fullmatch(d.get('digest','')) or
        type(d.get('size')) is not int or not 0<d['size']<=cap):
        raise ValueError('invalid OCI descriptor')
    return d['digest'],d['size']


def checked(raw,d,cap):
    h,n=descriptor(d,cap)
    if len(raw)!=n or digest(raw)!=h:
        raise ValueError('OCI descriptor content mismatch')
    return json.loads(raw)


def choose(index):
    if 'manifests' not in index:
        return None
    rows=[d for d in index['manifests'] if d.get('platform',{}).get('os')=='linux'
          and d.get('platform',{}).get('architecture')=='amd64'
          and d.get('platform',{}).get('variant','') in ('','v1')]
    if len(rows)!=1:
        raise ValueError('ambiguous linux/amd64 OCI manifest')
    descriptor(rows[0],META)
    return rows[0]


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        from urllib.parse import urlparse
        if urlparse(newurl).scheme!='https':
            raise ValueError('non-HTTPS registry redirect')
        result=super().redirect_request(req,fp,code,msg,headers,newurl)
        if result is not None and urlparse(req.full_url).netloc!=urlparse(newurl).netloc:
            result.remove_header('Authorization')
        return result


def fetch(opener,url,cap,guard,*,token=None,dest=None):
    headers={'Accept':ACCEPT}
    if token is not None:
        headers['Authorization']='Bearer '+token
    req=urllib.request.Request(url,headers=headers)
    total=0
    data=bytearray()
    with opener.open(req,timeout=min(30,guard.remaining())) as source:
        out=dest.open('xb') if dest is not None else None
        try:
            while True:
                guard.remaining()
                b=source.read(min(1024**2,cap-total+1))
                if not b:
                    break
                total+=len(b)
                if total>cap:
                    raise ValueError('registry object exceeds reservation')
                if out is None:
                    data.extend(b)
                elif out.write(b)!=len(b):
                    raise OSError('short OCI input write')
        finally:
            if out is not None:
                out.close()
    return bytes(data) if dest is None else total


def acquire(root,seconds):
    guard=Guard(seconds,1)
    real_directory(root.parent)
    root.mkdir(mode=0o700)
    opener=urllib.request.build_opener(SafeRedirect())
    token=json.loads(fetch(opener,'https://auth.docker.io/token?service=registry.docker.io&scope=repository:library/debian:pull',META,guard))['token']
    raw=fetch(opener,REGISTRY+'manifests/'+BASE,META,guard,token=token)
    if digest(raw)!=BASE:
        raise ValueError('public root pin mismatch')
    (root/'index.json').write_bytes(raw)
    selected=choose(json.loads(raw))
    manifest=raw if selected is None else fetch(opener,REGISTRY+'manifests/'+selected['digest'],META,guard,token=token)
    m=json.loads(manifest) if selected is None else checked(manifest,selected,META)
    (root/'oci-manifest.json').write_bytes(manifest)
    ch,cn=descriptor(m['config'],META)
    config=fetch(opener,REGISTRY+'blobs/'+ch,cn,guard,token=token)
    checked(config,m['config'],META)
    (root/'config.json').write_bytes(config)
    if len(m['layers'])!=1:
        raise ValueError('reviewed base is not a single OCI layer')
    lh,ln=descriptor(m['layers'][0],COMPRESSED)
    fetch(opener,REGISTRY+'blobs/'+lh,ln,guard,token=token,dest=root/'layer.tar.gz')
    receipt=verify(root,guard)
    print('ACTUAL_PINNED_OCI_ROOT_RECEIPT='+encode(receipt).decode().strip(),flush=True)
    print('ACTUAL_PINNED_OCI_ROOT_RECEIPT_SHA256='+hashlib.sha256(encode(receipt)).hexdigest(),flush=True)
    return receipt


def verify(root,guard,*,published_seal=None):
    real_directory(root)
    names={'index.json','oci-manifest.json','config.json','layer.tar.gz'}
    if published_seal is not None:
        if not re.fullmatch(r'[0-9a-f]{64}',published_seal) or not os.statvfs(root).f_flag & os.ST_RDONLY:
            raise ValueError('published root requires independent seal and read-only mount')
        names|={'attempt.json','manifest.json'}
    if {p.name for p in root.iterdir()}!=names:
        raise ValueError('unexpected OCI root input layout')
    index=bounded_read(root/'index.json',META,guard)
    if digest(index)!=BASE:
        raise ValueError('root index pin mismatch')
    selected=choose(json.loads(index))
    manifest=bounded_read(root/'oci-manifest.json',META,guard)
    if selected is None:
        if manifest!=index:
            raise ValueError('single manifest mismatch')
        m=json.loads(manifest)
    else:
        m=checked(manifest,selected,META)
    c=checked(bounded_read(root/'config.json',META,guard),m['config'],META)
    if c.get('architecture')!='amd64' or c.get('os')!='linux':
        raise ValueError('wrong OCI root platform')
    if len(m['layers'])!=1 or len(c['rootfs']['diff_ids'])!=1 or c['rootfs']['type']!='layers':
        raise ValueError('unsupported multi-layer root')
    d=m['layers'][0]
    if d.get('mediaType') not in ('application/vnd.oci.image.layer.v1.tar+gzip','application/vnd.docker.image.rootfs.diff.tar.gzip'):
        raise ValueError('unsupported root compression')
    seal,size=descriptor(d,COMPRESSED)
    n,h=sha_file(root/'layer.tar.gz',size,guard)
    if n!=size or 'sha256:'+h!=seal:
        raise ValueError('root compressed layer pin mismatch')
    full=hashlib.sha256()
    expanded=0
    with gzip.open(root/'layer.tar.gz','rb') as f:
        while True:
            guard.remaining()
            b=f.read(min(1024**2,EXPANDED-expanded+1))
            if not b:
                break
            expanded+=len(b)
            if expanded>EXPANDED:
                raise ValueError('expanded root cap exceeded')
            full.update(b)
    if 'sha256:'+full.hexdigest()!=c['rootfs']['diff_ids'][0]:
        raise ValueError('root diff ID mismatch')
    files={}
    for name,cap in (('index.json',META),('oci-manifest.json',META),('config.json',META),('layer.tar.gz',COMPRESSED)):
        count,h=sha_file(root/name,cap,guard)
        files[name]={'bytes':count,'sha256':h}
    receipt={'schema':1,'base':BASE,'platform':'linux/amd64','baseline':BASELINE,
             'dependency_manifest_sha256':SEAL,'expanded_tar_bytes':expanded,'files':files}
    if published_seal is not None:
        raw=encode(receipt)
        attempt=encode({'base':BASE,'receipt_sha256':published_seal,'reservation':TOTAL_CAP})
        if hashlib.sha256(raw).hexdigest()!=published_seal or bounded_read(root/'manifest.json',META,guard)!=raw or bounded_read(root/'attempt.json',4096,guard)!=attempt:
            raise ValueError('published root receipt mismatch')
    return receipt


def archive_name(name):
    # OCI tar commonly uses one leading "./". Root "." is allowed only as
    # a directory entry. Never accept an absolute path or parent traversal.
    if name.startswith('./'):
        name=name[2:]
    if name in ('','.'):
        return PurePosixPath('.')
    if name.startswith('/') or any(x in ('','.','..') for x in name.split('/')):
        raise ValueError('noncanonical OCI archive member')
    return PurePosixPath(name)


def verify_entries(root,guard):
    entries={}
    links={}
    logical=0
    with tarfile.open(root/'layer.tar.gz','r:gz') as tar:
        for m in tar:
            guard.remaining()
            p=archive_name(m.name)
            if (p in entries or len(entries)>=100000 or
                (p==PurePosixPath('.') and not m.isdir()) or m.sparse is not None or
                any(k.startswith(('GNU.sparse','SCHILY.xattr','SCHILY.acl')) for k in m.pax_headers)):
                raise ValueError('invalid or duplicate OCI archive entry')
            if m.isdir():
                entries[p]='dir'
            elif m.isreg():
                if not 0<=m.size<=EXPANDED-logical:
                    raise ValueError('root file payload cap exceeded')
                logical+=m.size
                entries[p]='file'
            elif m.issym():
                # Absolute symlinks are normal inside a root filesystem.
                # No archive member may traverse one during extraction.
                if not m.linkname or '\x00' in m.linkname:
                    raise ValueError('invalid root symlink')
                entries[p]='sym'
            elif m.islnk():
                entries[p]='hard'
                links[p]=archive_name(m.linkname)
            else:
                raise ValueError('special root filesystem entry rejected')
        for p in entries:
            if any(entries.get(parent,'dir')!='dir' for parent in p.parents):
                raise ValueError('OCI archive traverses non-directory')
        for p,target in links.items():
            if entries.get(target)!='file':
                raise ValueError('OCI hardlink target not a regular member')
    return len(entries),logical


def stage(root,dest,seconds,*,published_seal=None):
    guard=Guard(seconds,1)
    if os.geteuid()!=0 or os.uname().machine!='x86_64':
        raise ValueError('exclusive disposable root x86_64 required')
    receipt=verify(root,guard,published_seal=published_seal)
    count,logical=verify_entries(root,guard)
    real_directory(dest.parent)
    if dest.is_relative_to(root) or root.is_relative_to(dest):
        raise ValueError('root staging overlaps sealed input')
    if os.statvfs(dest.parent).f_bavail*os.statvfs(dest.parent).f_frsize<EXPANDED+1024**3:
        raise ValueError('root staging reserve unavailable')
    dest.mkdir(mode=0o700)
    # Exact trusted OCI hash, bounded entries, exclusive empty destination,
    # no symlink ancestor or special entries. External executor blocks network.
    guard.run(Path('/'),'tar','--numeric-owner','--same-owner','--same-permissions',
              '--delay-directory-restore','-xzf',str(root/'layer.tar.gz'),'-C',str(dest))
    if verify(root,guard,published_seal=published_seal)!=receipt:
        raise ValueError('root donor changed while extracting')
    raw=guard.run(Path('/'),'chroot',str(dest),'/usr/bin/dpkg-query','-W',
                  '-f=${Package}\t${Version}\t${Architecture}\t${db:Status-Abbrev}\n')
    actual=hashlib.sha256(b'\n'.join(sorted(raw.splitlines()))+b'\n').hexdigest()
    if actual!=BASELINE:
        raise ValueError('actual clean root package inventory differs from qualified host bundle')
    print('ACTUAL_EXACT_DEBIAN_ROOT_BASELINE_PASS='+actual,flush=True)
    print('ROOT_STAGED_ENTRIES='+str(count)+' LOGICAL_BYTES='+str(logical),flush=True)
    return receipt


def deliver(root,expected,evidence,seconds):
    # Distinct root-only generation. Existing 95-file generation is read
    # only, never copied or rewritten. No provider image/VM operations.
    guard=Guard(seconds,1)
    if seconds>900:
        raise ValueError('root delivery deadline too long')
    owner_gate(evidence,guard.deadline)
    receipt=verify(root,guard)
    raw=encode(receipt)
    if hashlib.sha256(raw).hexdigest()!=expected:
        raise ValueError('independent actual root receipt mismatch')
    if sum(x['bytes'] for x in receipt['files'].values())+2*META+6*4096>TOTAL_CAP:
        raise ValueError('root ingress reserve exceeded')
    import modal
    from modal.exception import NotFoundError
    if importlib.metadata.version('modal')!='1.6.4':
        raise ValueError('SDK drift')
    w=modal.Workspace.from_context()
    w.hydrate()
    if w.name!='seanemcee':
        raise ValueError('workspace mismatch')
    inspect_provider(modal)
    if json.loads(subprocess.check_output(['modal','container','list','--env','main','--json'],
                   timeout=min(30,guard.remaining()),text=True))!=[]:
        raise ValueError('active containers; root-only delivery blocked')
    vol=modal.Volume.from_name(VOLUME,environment_name='main',create_if_missing=False)
    verify_receipts(lambda key,limit:read_bounded(vol,ROOT+key,limit))
    def bill():
        guard.remaining()
        s=w.billing.summary(cycle='2026-12')
        if any(type(v) is not Decimal or not v.is_finite() for v in (s.metered_cost,s.billed_cost)) or s.billed_cost!=0 or s.metered_cost<0 or max(s.metered_cost,Decimal('1.61507752'))+7>30:
            raise ValueError('root delivery spending gate failed')
        return s.metered_cost
    initial=bill()
    try:
        if next(iter(vol.iterdir(PREFIX,recursive=False)),None) is not None:
            raise FileExistsError('root generation already exists; no retry')
    except (NotFoundError,FileNotFoundError):
        pass
    owner_gate(evidence,guard.deadline)
    attempt=encode({'base':BASE,'receipt_sha256':expected,'reservation':TOTAL_CAP})
    with vol.batch_upload(force=False) as batch:
        batch.put_file(io.BytesIO(attempt),'/'+PREFIX+'attempt.json')
    if read_bounded(vol,PREFIX+'attempt.json',len(attempt))!=attempt:
        raise ValueError('root attempt readback mismatch')
    owner_gate(evidence,guard.deadline)
    bill()
    with vol.batch_upload(force=False) as batch:
        for name in receipt['files']:
            guard.remaining()
            batch.put_file(str(root/name),'/'+PREFIX+name)
    for name,row in receipt['files'].items():
        n=0
        h=hashlib.sha256()
        for b in vol.read_file(PREFIX+name):
            guard.remaining()
            if not isinstance(b,bytes) or len(b)>row['bytes']-n:
                raise ValueError('root remote byte bound exceeded')
            n+=len(b)
            h.update(b)
        if n!=row['bytes'] or h.hexdigest()!=row['sha256']:
            raise ValueError('root remote readback differs')
    owner_gate(evidence,guard.deadline)
    if bill()<initial:
        raise ValueError('billing observation regressed')
    with vol.batch_upload(force=False) as batch:
        batch.put_file(io.BytesIO(raw),'/'+PREFIX+'manifest.json')
    if read_bounded(vol,PREFIX+'manifest.json',len(raw))!=raw:
        raise ValueError('root manifest readback differs')
    bill()
    print('EXACT_ROOT_REMOTE_READBACK_PASS='+PREFIX,flush=True)
    print('EXACT_ROOT_REMOTE_MANIFEST_SHA256='+expected,flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode',choices=('acquire','stage','deliver'))
    p.add_argument('--root',type=Path,required=True)
    p.add_argument('--seconds',type=int,required=True)
    p.add_argument('--destination',type=Path)
    p.add_argument('--owner-evidence',type=Path)
    p.add_argument('--seal')
    a=p.parse_args()
    if a.mode=='acquire':
        acquire(a.root,a.seconds)
    elif a.mode=='stage' and a.destination:
        stage(a.root,a.destination,a.seconds,published_seal=a.seal)
    elif a.mode=='deliver' and a.owner_evidence and a.seal and a.owner_evidence.stat().st_size<=4096:
        deliver(a.root,a.seal,json.loads(a.owner_evidence.read_text()),a.seconds)
    else:
        p.error('explicit root operation arguments required')
