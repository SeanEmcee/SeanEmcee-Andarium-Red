"""Actual offline synchronization and LFS admission for an initialized candidate.

No allocation, original producer patch, prepared marker or compile admission.
Only use on an exclusive disposable writable candidate with outbound network
blocked by the executor and an external hard timeout. A failure rejects the
whole candidate. This verifies an existing initialized Repo control checkout;
it does not synthesize .repo or claim a new network-free repo init.
"""
import argparse
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import selectors
import stat
import subprocess
import sys
import tempfile
from time import monotonic
import xml.etree.ElementTree as ET

from modal_existing_input_evidence import CAP, pins
from modal_restored_base_verify import verify_projects

MANIFEST_COMMIT = 'b51a0c449a3279ca55fb6d4d91d2143e42e2fff5'
MANIFEST_TREE = 'c000d649707d0689e3cc05dbdc2c09971409cb86'
KERNARIUM = 'fbe12ee72d195f0241c4fc24090a98b259026604'
HEX40 = re.compile(r'[0-9a-f]{40}')
POINTER = re.compile(rb'version https://git-lfs.github.com/spec/v1\noid sha256:([0-9a-f]{64})\nsize (0|[1-9][0-9]*)\n')
LFS_LINE = re.compile(rb'([0-9a-f]{64}) ([*-]) (.+)')
MAX_REPORT = 8 * 1024**2
# Tree inventories are streamed, not treated as ordinary command reports.
# Bound record size, total bytes and entries independently; never allocate
# a full recursive tree report. Object checks use fixed small batches.
TREE_RECORD_CAP = 64 * 1024
TREE_STREAM_CAP = 256 * 1024**2
TREE_ENTRY_CAP = 1_000_000
OBJECT_BATCH = 4096


class Guard:
    def __init__(self, seconds, max_lfs_bytes):
        if type(seconds) is not int or not 0 < seconds <= 1800:
            raise ValueError('invalid phase deadline')
        if type(max_lfs_bytes) is not int or not 0 < max_lfs_bytes <= 1024**3 * 64:
            raise ValueError('invalid LFS payload reservation')
        self.deadline = monotonic() + seconds
        self.limit = max_lfs_bytes
        self.bytes = 0
        self.files = 0
        self.env = {k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
        self.env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL='/dev/null',
                        GIT_ALLOW_PROTOCOL='', GIT_NO_LAZY_FETCH='1',
                        GIT_TERMINAL_PROMPT='0', GIT_LFS_SKIP_SMUDGE='1',
                        GIT_OPTIONAL_LOCKS='0')

    def remaining(self):
        left = self.deadline-monotonic()
        if left <= 0:
            raise TimeoutError('offline phase deadline reached')
        return left

    def run(self, cwd, *args, cap=MAX_REPORT, input_bytes=None, object_directory=None):
        env=self.env
        if object_directory is not None:
            real_directory(object_directory)
            env=self.env|{'GIT_OBJECT_DIRECTORY':str(object_directory)}
        with tempfile.TemporaryFile() as report:
            subprocess.run(args,cwd=cwd,env=env,
                           **({'stdin':subprocess.DEVNULL} if input_bytes is None else {'input':input_bytes}),
                           stdout=report,check=True,timeout=self.remaining())
            if report.tell()>cap:
                raise ValueError('offline command report exceeded bound')
            report.seek(0)
            data=report.read(cap+1)
        self.remaining()
        return data

    def tree_records(self,cwd,*args):
        """Yield complete bounded NUL records; enforce deadline even on silence."""
        pending=b''
        total=count=0
        with subprocess.Popen(args,cwd=cwd,env=self.env,stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE) as proc:
            try:
                with selectors.DefaultSelector() as sel:
                    sel.register(proc.stdout,selectors.EVENT_READ)
                    while True:
                        if not sel.select(self.remaining()):
                            raise TimeoutError('offline tree inventory deadline reached')
                        block=os.read(proc.stdout.fileno(),64*1024)
                        if not block:
                            break
                        total+=len(block)
                        if total>TREE_STREAM_CAP:
                            raise ValueError('pinned tree stream exceeds byte bound')
                        parts=(pending+block).split(b'\0')
                        pending=parts.pop()
                        if len(pending)>TREE_RECORD_CAP:
                            raise ValueError('pinned tree record exceeds bound')
                        for record in parts:
                            count+=1
                            if count>TREE_ENTRY_CAP or not 0<len(record)<=TREE_RECORD_CAP:
                                raise ValueError('pinned tree inventory exceeds record bound')
                            self.remaining()
                            yield record
                if pending:
                    raise ValueError('truncated pinned Git tree record')
                if proc.wait(timeout=self.remaining())!=0:
                    raise subprocess.CalledProcessError(proc.returncode,args)
                self.remaining()
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()

    def git(self, cwd, *args, **kw):
        return self.run(cwd,'git',*args,**kw)


def real_directory(path):
    if not path.is_absolute() or path.is_symlink() or not path.is_dir() or path.resolve(strict=True)!=path:
        raise ValueError('missing or redirected directory: '+str(path))
    return path


def check_git_root(guard, path, boundary, revision, tree=None):
    real_directory(path)
    if not HEX40.fullmatch(revision) or (tree is not None and not HEX40.fullmatch(tree)):
        raise ValueError('independent Git identity required')
    lines=guard.git(path,'rev-parse','--path-format=absolute','--show-toplevel',
                    '--absolute-git-dir','--git-common-dir','HEAD','HEAD^{tree}').decode().splitlines()
    # Distinguish identity failures without accepting a different pin or
    # exposing arbitrary Git output. Preserve all original confinement checks.
    if len(lines)!=5:
        raise ValueError('Git identity field count differs: '+str(path))
    if Path(lines[0]).resolve(strict=True)!=path:
        raise ValueError('Git worktree root mismatch: '+str(path))
    if any(not Path(x).resolve(strict=True).is_relative_to(boundary) for x in lines[1:3]):
        raise ValueError('Git metadata escapes boundary: '+str(path))
    if not HEX40.fullmatch(lines[3]) or not HEX40.fullmatch(lines[4]):
        raise ValueError('invalid observed Git revision/tree: '+str(path))
    if lines[3]!=revision:
        raise ValueError('Git revision mismatch: '+str(path)+' expected='+revision+' actual='+lines[3])
    if tree is not None and lines[4]!=tree:
        raise ValueError('Git tree mismatch: '+str(path)+' expected='+tree+' actual='+lines[4])
    if guard.git(path,'status','--porcelain','--untracked-files=normal'):
        raise ValueError('dirty Git checkout: '+str(path))


def lfs_entries(guard, project):
    raw=guard.git(project,'lfs','ls-files','--long','--include=','--exclude=','HEAD')
    entries=[]
    seen=set()
    for line in raw.splitlines():
        m=LFS_LINE.fullmatch(line)
        if m is None:
            raise ValueError('unrecognized LFS listing')
        oid=m[1].decode('ascii')
        name=m[3].decode('utf-8',errors='strict')
        rel=PurePosixPath(name)
        if (rel.is_absolute() or not name or any(x in ('','.','..') for x in name.split('/')) or
            name in seen or '\x00' in name):
            raise ValueError('invalid LFS path')
        seen.add(name)
        obj='HEAD:'+name
        size_raw=guard.git(project,'cat-file','-s',obj,cap=64).strip()
        if not size_raw.isdigit() or not 0<int(size_raw)<=1024:
            raise ValueError('LFS listing does not identify a bounded pointer')
        pointer=guard.git(project,'cat-file','blob',obj,cap=1024)
        p=POINTER.fullmatch(pointer)
        if p is None or p[1].decode('ascii')!=oid:
            raise ValueError('LFS pointer identity mismatch')
        size=int(p[2])
        if guard.bytes+size>guard.limit:
            raise ValueError('LFS payload reservation exceeded')
        guard.bytes+=size
        entries.append((name,oid,size))
    return entries


def verify_payload(guard,path,oid,size,*,sink=None):
    """Read exactly the independently pinned payload; optionally stage it."""
    if path.is_symlink() or path.resolve(strict=True)!=path:
        raise ValueError('redirected LFS object')
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as raw:
        initial=os.fstat(raw.fileno())
        if not stat.S_ISREG(initial.st_mode) or initial.st_size!=size:
            raise ValueError('LFS object size or type mismatch')
        digest=hashlib.sha256()
        remaining=size
        while remaining:
            guard.remaining()
            block=raw.read(min(remaining,1024**2))
            if not block:
                raise ValueError('truncated LFS object')
            if sink is not None and sink.write(block)!=len(block):
                raise OSError('short LFS object staging write')
            remaining-=len(block)
            digest.update(block)
        final=os.fstat(raw.fileno())
        if raw.read(1) or digest.hexdigest()!=oid or (initial.st_size,initial.st_mtime_ns,initial.st_ctime_ns)!=(final.st_size,final.st_mtime_ns,final.st_ctime_ns):
            raise ValueError('LFS object digest or stability mismatch')


def install_local_lfs(guard,project,boundary,payload_root,entries,*,source_layout='sealed'):
    """Deliver actual missing LFS objects from an independent local source.

    The original pinned HEAD pointer supplies object identity and size.
    Exclusive disposable candidate and external network isolation required.
    No provider calls, source object edits, fetches, or overwrite of objects.
    """
    import shutil
    real_directory(boundary)
    real_directory(payload_root)
    if payload_root.is_relative_to(boundary) or boundary.is_relative_to(payload_root):
        raise ValueError('LFS input source overlaps writable candidate')
    if source_layout not in ('sealed','retained-worktree'):
        raise ValueError('unknown LFS donor layout')
    if source_layout=='retained-worktree' and not os.statvfs(payload_root).f_flag & os.ST_RDONLY:
        raise ValueError('retained source donor must be a read-only filesystem')
    relative_project=project.relative_to(boundary)
    rows=guard.git(project,'lfs','env').decode().splitlines()
    dirs=[x.removeprefix('LocalMediaDir=') for x in rows if x.startswith('LocalMediaDir=')]
    if len(dirs)!=1:
        raise ValueError('unknown LFS storage location')
    media=Path(dirs[0])
    if not media.is_absolute() or media.resolve(strict=False)!=media or not media.is_relative_to(boundary):
        raise ValueError('LFS storage escapes candidate')
    # All path components are owned by the exclusive candidate writer.
    media.mkdir(parents=True,exist_ok=True)
    real_directory(media)
    installed=0
    for name,oid,size in entries:
        if not re.fullmatch(r'[0-9a-f]{64}',oid):
            raise ValueError('invalid LFS object identity')
        target=media/oid[:2]/oid[2:4]/oid
        for directory in (target.parent.parent,target.parent):
            if directory.is_symlink():
                raise ValueError('redirected LFS object directory')
            directory.mkdir(exist_ok=True)
            real_directory(directory)
        if target.exists() or target.is_symlink():
            verify_payload(guard,target,oid,size)
            continue
        source=(payload_root/oid if source_layout=='sealed' else
                payload_root/relative_project/name)
        if not source.resolve(strict=True).is_relative_to(payload_root):
            raise ValueError('LFS source escaped donor root')
        if shutil.disk_usage(target.parent).free<size+1024**2:
            raise ValueError('insufficient LFS staging space')
        fd,tempname=tempfile.mkstemp(prefix='.andarium-lfs-',dir=target.parent)
        temp=Path(tempname)
        try:
            with os.fdopen(fd,'wb') as sink:
                verify_payload(guard,source,oid,size,sink=sink)
                sink.flush()
                os.fsync(sink.fileno())
            guard.remaining()
            # Exclusive publication on same filesystem; no replacement.
            os.link(temp,target,follow_symlinks=False)
            verify_payload(guard,target,oid,size)
            installed+=size
        finally:
            temp.unlink()
    print('LOCAL_SEALED_LFS_DELIVERED_BYTES='+str(installed),flush=True)


def verify_lfs(guard, project, *, materialize, payload_root=None, boundary=None, source_layout='sealed'):
    entries=lfs_entries(guard,project)
    return _verify_discovered_lfs(guard,project,entries,materialize=materialize,
        payload_root=payload_root,boundary=boundary,source_layout=source_layout)


def _verify_discovered_lfs(guard,project,entries,*,materialize,payload_root,boundary,source_layout):
    """Serial continuation after exact pointer discovery and byte reservation."""
    guard.remaining()
    if not entries:
        return 0
    if materialize:
        guard.git(project,'lfs','install','--local')
        if payload_root is not None:
            install_local_lfs(guard,project,boundary,payload_root,entries,source_layout=source_layout)
        guard.git(project,'lfs','checkout')
    # Verify the local LFS object store AND the actual working file, not just
    # the ls-files marker (which does not prove hash equality).
    guard.git(project,'lfs','fsck','--objects','--pointers','HEAD')
    for name,oid,size in entries:
        target=project/name
        if target.resolve(strict=True)!=target or target.is_symlink():
            raise ValueError('redirected LFS payload')
        fd=os.open(target,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,'rb') as f:
            initial=os.fstat(f.fileno())
            if not stat.S_ISREG(initial.st_mode) or initial.st_size!=size:
                raise ValueError('unmaterialized or wrong-size LFS payload: '+name)
            h=hashlib.sha256()
            left=size
            while left:
                guard.remaining()
                block=f.read(min(left,1024**2))
                if not block:
                    raise ValueError('truncated LFS payload')
                left-=len(block)
                h.update(block)
            final=os.fstat(f.fileno())
            if f.read(1) or h.hexdigest()!=oid or (initial.st_size,initial.st_mtime_ns,initial.st_ctime_ns)!=(final.st_size,final.st_mtime_ns,final.st_ctime_ns):
                raise ValueError('LFS payload digest or stability mismatch: '+name)
        guard.files+=1
    print('LFS_PROJECT_VERIFIED path='+project.name+' files='+str(len(entries)),flush=True)
    return len(entries)


def read_bounded_file(path, cap):
    if path.is_symlink() or not path.is_file():
        raise ValueError('missing regular control file')
    with path.open('rb') as f:
        data=f.read(cap+1)
    if not data or len(data)>cap:
        raise ValueError('control file outside size bound')
    return data


def verify_manifest_entry(guard,control,manifests):
    """Accept exactly the pinned default manifest in either real Repo layout.

    Modern Repo XmlManifest.Link writes an include wrapper; older Repo uses a
    symlink. Never accept a redirect, arbitrary XML, or an untracked include.
    """
    path=control/'manifest.xml'
    target=manifests/'default.xml'
    if target.is_symlink() or target.resolve(strict=True)!=target:
        raise ValueError('redirected pinned default manifest')
    raw=read_bounded_file(target,CAP)
    if guard.git(manifests,'cat-file','blob','HEAD:default.xml',cap=CAP)!=raw:
        raise ValueError('default manifest differs from pinned Git blob')
    if path.is_symlink():
        if path.resolve(strict=True)!=target:
            raise ValueError('legacy manifest symlink does not name pinned default')
        print('OFFLINE_MANIFEST_LAYOUT=verified-legacy-symlink',flush=True)
        return
    wrapper=read_bounded_file(path,16384)
    if b'<!DOCTYPE' in wrapper.upper() or b'<!ENTITY' in wrapper.upper():
        raise ValueError('unsupported manifest wrapper declaration')
    root=ET.fromstring(wrapper)
    children=list(root)
    if (root.tag!='manifest' or root.attrib or len(children)!=1 or
        (root.text or '').strip()):
        raise ValueError('unexpected generated manifest wrapper')
    include=children[0]
    if (include.tag!='include' or include.attrib!={'name':'default.xml'} or
        list(include) or (include.text or '').strip() or (include.tail or '').strip()):
        raise ValueError('manifest wrapper does not exclusively include pinned default')
    print('OFFLINE_MANIFEST_LAYOUT=verified-generated-include',flush=True)


def manifest_map(raw):
    if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():
        raise ValueError('unexpected XML declaration')
    result={}
    for p in ET.fromstring(raw).iter('project'):
        name=p.get('path') or p.get('name')
        if not name or name in result:
            raise ValueError('duplicate or missing Repo project')
        result[name]=p.get('revision','')
    return result


def initialize_control(aosp,kernarium,repo_source,manifest_source,repo_revision,repo_tree,seconds):
    """Run real Repo init using only independently identified local Git inputs.

    Requires an empty disposable workspace; never reinitialize the preserved
    source snapshot or replace existing .repo state. The executor must block
    outbound networking and enforce a hard timeout. Git URL rewrites are
    process-local and restricted to the two reviewed repositories.
    """
    guard=Guard(seconds,1)
    for directory in (aosp,kernarium,repo_source,manifest_source):
        real_directory(directory)
    if any(aosp.iterdir()):
        raise ValueError('offline initialization requires an empty candidate')
    for source in (kernarium,repo_source,manifest_source):
        if source.is_relative_to(aosp) or aosp.is_relative_to(source):
            raise ValueError('overlapping initialization source and candidate')
    check_git_root(guard,kernarium,kernarium,KERNARIUM)
    check_git_root(guard,repo_source,repo_source,repo_revision,repo_tree)
    check_git_root(guard,manifest_source,manifest_source,MANIFEST_COMMIT,MANIFEST_TREE)
    launcher=repo_source/'repo'
    if launcher.is_symlink() or not launcher.is_file():
        raise ValueError('reviewed local Repo launcher absent')
    base=kernarium/'android/lineage-24/metadata/base-manifest.xml'
    expected=pins(read_bounded_file(base,CAP))
    manifest_url='https://github.com/LineageOS/android.git'
    repo_url='https://gerrit.googlesource.com/git-repo'
    # Preserve the original public remote strings in .repo configuration.
    # Only Git accesses the local mirror, and no other network protocol is
    # admitted during init. No global Git config changes are performed.
    config=(
        ('url.'+repo_source.as_uri()+'.insteadOf',repo_url),
        ('url.'+manifest_source.as_uri()+'.insteadOf',manifest_url),
        ('user.name','Andarium offline source preparation'),
        ('user.email','andarium@localhost.invalid'),
    )
    guard.env['GIT_ALLOW_PROTOCOL']='file'
    guard.env['GIT_CONFIG_COUNT']=str(len(config))
    for index,(key,value) in enumerate(config):
        guard.env['GIT_CONFIG_KEY_'+str(index)]=key
        guard.env['GIT_CONFIG_VALUE_'+str(index)]=value
    guard.run(aosp,sys.executable,'-B',str(launcher),'init',
              '-u',manifest_url,'-b',MANIFEST_COMMIT,
              '--manifest-depth=1','--git-lfs','--partial-clone','--clone-filter=blob:none',
              '--repo-url='+repo_url,'--repo-rev='+repo_revision,
              '--no-repo-verify','--no-clone-bundle')
    # Disallow even file transport after initialization; verify actual output
    # with the same control identity checks as a restored workspace.
    guard.env['GIT_ALLOW_PROTOCOL']=''
    for key in tuple(guard.env):
        if key.startswith('GIT_CONFIG_KEY_') or key.startswith('GIT_CONFIG_VALUE_') or key=='GIT_CONFIG_COUNT':
            del guard.env[key]
    control=real_directory(aosp/'.repo')
    manifests=real_directory(control/'manifests')
    code=real_directory(control/'repo')
    check_git_root(guard,manifests,control,MANIFEST_COMMIT,MANIFEST_TREE)
    check_git_root(guard,code,control,repo_revision,repo_tree)
    verify_manifest_entry(guard,control,manifests)
    if guard.git(manifests,'config','--get','remote.origin.url').decode().strip()!=manifest_url:
        raise ValueError('initialized manifest remote changed')
    if guard.git(code,'config','--get','remote.origin.url').decode().strip()!=repo_url:
        raise ValueError('initialized Repo remote changed')
    pin=control/'local_manifests'/'pin.xml'
    if pin.exists() or pin.is_symlink():
        raise ValueError('unexpected preexisting pin manifest')
    guard.run(kernarium,sys.executable,'-B',str(kernarium/'android/lineage-24/tools/render-pin-manifest.py'),
              '--base-manifest',str(base),'--output',str(pin))
    read_bounded_file(pin,CAP)
    installed=code/'repo'
    if installed.is_symlink() or not installed.is_file():
        raise ValueError('installed pinned Repo launcher absent')
    current=manifest_map(guard.run(aosp,sys.executable,'-B',str(installed),'manifest'))
    if set(current)!=set(expected):
        raise ValueError('initialized effective project set differs')
    # Branch-read projects are pinned by the original renderer; tagged
    # entries may remain tag expressions, so exact HEAD checks belong to sync.
    print('OFFLINE_REAL_REPO_INIT_CONTROL_PASS repo='+repo_revision+' manifest='+MANIFEST_COMMIT+' projects='+str(len(current)),flush=True)
    print('NO_PROJECT_SYNC_OR_PREPARED_MARKER',flush=True)


def object_report(guard,cwd,args,oids,*,allow_missing,boundary=None):
    """Inspect local objects without inheriting partial-clone promisor config.

    Debian Git 2.39.5 can exit 128 on a missing promised blob even with
    GIT_NO_LAZY_FETCH=1. An empty SHA-1 Git metadata view borrows only the
    verified local object directory (including its existing alternates).
    No remote, copied object store, config mutation or lazy fetch is needed.
    Preserve the same bounded exact OID reports and donor delivery checks.
    """
    if not oids:
        return {},[]
    boundary=real_directory(cwd if boundary is None else boundary)
    objects=Path(guard.run(cwd,*args,'rev-parse','--path-format=absolute','--git-path','objects',
                           cap=4096).decode().strip()).resolve(strict=True)
    if not objects.is_dir() or not objects.is_relative_to(boundary):
        raise ValueError('Git inventory object directory escapes admitted boundary')
    if guard.run(cwd,*args,'rev-parse','--show-object-format',cap=128)!=b'sha1\n':
        raise ValueError('Git inventory requires SHA-1 object format')
    found={}
    missing=[]
    with tempfile.TemporaryDirectory(prefix='andarium-object-view-') as temp:
        view=Path(temp).resolve(strict=True)
        guard.git(view,'init','--bare','--object-format=sha1','--template=','--quiet',str(view))
        local=('git','--git-dir='+str(view))
        # Empty template and no global/system config: refuse a view with
        # unexpected inherited remote or partial clone configuration.
        config=guard.run(view,*local,'config','--local','--name-only','--list',cap=4096).decode().splitlines()
        if any(key.lower().startswith(('remote.','extensions.partialclone','include.','includeif.')) for key in config):
            raise ValueError('unexpected configuration in isolated Git object view')
        for offset in range(0,len(oids),OBJECT_BATCH):
            order=oids[offset:offset+OBJECT_BATCH]
            report=guard.run(view,*local,'cat-file','--batch-check=%(objectname) %(objecttype) %(objectsize)',
                             input_bytes=('\n'.join(order)+'\n').encode(),object_directory=objects)
            rows=report.decode('ascii').splitlines()
            if len(rows)!=len(order):
                raise ValueError('incomplete Git object report')
            for oid,row in zip(order,rows):
                fields=row.split()
                if allow_missing and fields==[oid,'missing']:
                    missing.append(oid)
                elif len(fields)==3 and fields[:2]==[oid,'blob'] and fields[2].isdigit():
                    found[oid]=int(fields[2])
                else:
                    kind='missing' if fields==[oid,'missing'] else ('non-blob' if len(fields)==3 and fields[0]==oid else 'malformed')
                    raise ValueError('unexpected local or retained blob report: '+oid+' kind='+kind)
            guard.remaining()
    return found,missing

def required_blobs(guard,aosp,path,revision):
    """Read the exact pinned tree and identify missing local checkout blobs.

    No fetch or lazy materialization. Gitlinks are not blobs; submodule
    completeness remains a separate gate. Caller supplies independent pin.
    """
    if not HEX40.fullmatch(revision) or not re.fullmatch(r'[A-Za-z0-9_./+-]+',path) or any(p in ('','.','..') for p in path.split('/')):
        raise ValueError('invalid pinned object inventory scope')
    control=real_directory(aosp/'.repo')
    gitdir=control/'projects'/(path+'.git')
    if not gitdir.is_dir() or not gitdir.resolve(strict=True).is_relative_to(control):
        raise ValueError('missing or redirected Repo project Git directory')
    args=('git','--git-dir='+str(gitdir))
    oids=set()
    print('PINNED_GIT_INVENTORY_BEGIN path='+path,flush=True)
    # Consume the actual pinned tree as a sequence, preserving type and
    # identity checks, but never requiring its entire path listing in RAM.
    from contextlib import closing
    with closing(guard.tree_records(aosp,*args,'ls-tree','-r','-z','--full-tree',revision)) as records:
        for record in records:
            meta,sep,name=record.partition(b'\t')
            fields=meta.split(b' ')
            if not sep or not name or len(fields)!=3 or not re.fullmatch(rb'[0-9a-f]{40}',fields[2]):
                raise ValueError('invalid pinned Git tree listing')
            if fields[1]==b'blob':
                oids.add(fields[2].decode())
            elif fields[1]!=b'commit':
                raise ValueError('unexpected Git tree object type')
    if not oids:
        return {},[]
    order=sorted(oids)
    found,missing=object_report(guard,aosp,args,order,allow_missing=True)
    print('PINNED_GIT_BLOBS path='+path+' total='+str(len(order))+' missing='+str(len(missing)),flush=True)
    return found,missing


def pinned_regular_paths(guard,aosp,args,revision,missing):
    """Resolve missing identities only through the independently pinned tree.

    Select one deterministic regular-file path per object; never use an
    arbitrary donor path, symlink blob, or unpinned working tree listing.
    """
    from contextlib import closing
    wanted=set(missing)
    result={}
    with closing(guard.tree_records(aosp,*args,'ls-tree','-r','-z','--full-tree',revision)) as rows:
        for row in rows:
            meta,sep,name=row.partition(b'\t')
            fields=meta.split(b' ')
            if not sep or len(fields)!=3 or not name or not re.fullmatch(rb'[0-9a-f]{40}',fields[2]):
                raise ValueError('invalid pinned Git tree listing')
            oid=fields[2].decode()
            if oid not in wanted or oid in result:
                continue
            if fields[0] not in (b'100644',b'100755') or fields[1]!=b'blob':
                continue
            parts=os.fsdecode(name).split('/')
            if any(x in ('','.','..') for x in parts) or len(parts)>256:
                raise ValueError('invalid pinned donor file path')
            result[oid]=tuple(parts)
    if set(result)!=wanted:
        raise ValueError('retained missing object has no pinned regular file: '+min(wanted-set(result)))
    return result


def pinned_donor_file(guard,worktree,parts,oid,*,donor_root,expected_size=None):
    """Prove exact blob bytes from an immutable pinned regular checkout file.

    A materialized checkout may contain a blob no longer present in its
    local promisor object store. This is an explicit second representation
    of the same pinned object, not a network or unverified content fallback.
    Refuse symlink traversal, special files, writable mounts, stale identity,
    smudged LFS content and oversized or changing files.
    """
    guard.remaining()
    from modal_changed_layer import descriptor_mount_id
    real_directory(donor_root)
    if not worktree.is_relative_to(donor_root) or worktree==donor_root or not HEX40.fullmatch(oid) or not parts:
        raise ValueError('invalid pinned donor scope')
    components=worktree.relative_to(donor_root).parts+tuple(parts)
    if any(not isinstance(x,str) or x in ('','.','..') or '/' in x or '\0' in x for x in components):
        raise ValueError('invalid pinned donor component')
    flags=os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC
    directory=os.open(donor_root,flags|os.O_DIRECTORY)
    try:
        mount_id=descriptor_mount_id(directory)
        def check_mount(fd):
            if descriptor_mount_id(fd)!=mount_id or not os.fstatvfs(fd).f_flag & os.ST_RDONLY:
                raise ValueError('pinned donor descriptor crosses admitted read-only mount')
        check_mount(directory)
        for component in components[:-1]:
            guard.remaining()
            child=os.open(component,flags|os.O_DIRECTORY,dir_fd=directory)
            os.close(directory)
            directory=child
            check_mount(directory)
        fd=os.open(components[-1],flags|os.O_NONBLOCK,dir_fd=directory)
        with os.fdopen(fd,'rb') as f:
            check_mount(f.fileno())
            initial=os.fstat(f.fileno())
            size=initial.st_size
            if not stat.S_ISREG(initial.st_mode) or not 0<=size<=64*1024**2 or (expected_size is not None and size!=expected_size):
                raise ValueError('pinned donor file size, type or mount differs')
            data=bytearray()
            while len(data)<size:
                guard.remaining()
                block=f.read(min(1024**2,size-len(data)))
                if not block:
                    raise ValueError('truncated pinned donor file')
                data.extend(block)
            if f.read(1):
                raise ValueError('pinned donor file grew')
            check_mount(f.fileno())
            final=os.fstat(f.fileno())
            if len(data)!=size or (initial.st_dev,initial.st_ino,initial.st_size,initial.st_mtime_ns,initial.st_ctime_ns)!=(final.st_dev,final.st_ino,final.st_size,final.st_mtime_ns,final.st_ctime_ns):
                raise ValueError('pinned donor file changed during read')
            if hashlib.sha1(b'blob '+str(size).encode()+b'\0'+data).hexdigest()!=oid:
                raise ValueError('pinned donor file blob identity mismatch: '+oid)
            guard.remaining()
            return bytes(data)
    finally:
        os.close(directory)


def deliver_missing_blobs(guard,aosp,donor,path,revision,remaining_bytes):
    """Import only missing pinned blobs from an existing read-only source.

    The expected set comes from the candidate's independently pinned commit,
    not the donor. Only exact independently pinned regular checkout bytes
    may supply a genuinely missing donor object. Refuse arbitrary worktree
    files, mismatched hashes, other object types and network fetches.
    The candidate is exclusive/disposable; no writes to the donor.
    """
    if type(remaining_bytes) is not int or not 0<=remaining_bytes<=1024**3:
        raise ValueError('invalid missing Git blob budget')
    found,missing=required_blobs(guard,aosp,path,revision)
    if not missing:
        return 0
    if not remaining_bytes:
        raise ValueError('missing pinned Git blobs without reserved bytes: '+path)
    real_directory(donor)
    real_directory(aosp)
    if not os.statvfs(donor).f_flag & os.ST_RDONLY:
        raise ValueError('Git donor must be a read-only filesystem')
    if donor.is_relative_to(aosp) or aosp.is_relative_to(donor):
        raise ValueError('Git donor overlaps candidate')
    worktree=real_directory(donor/path)
    identity=guard.git(worktree,'rev-parse','--path-format=absolute','--show-toplevel',
                       '--absolute-git-dir','--git-common-dir','HEAD').decode().splitlines()
    if (len(identity)!=4 or Path(identity[0]).resolve(strict=True)!=worktree or
        any(not Path(v).resolve(strict=True).is_relative_to(donor) for v in identity[1:3]) or
        identity[3]!=revision):
        raise ValueError('retained Git donor identity mismatch: '+path)
    # Resolve the candidate object store independently of the worktree,
    # including Repo's ordinary project-object symlink. Reject escapes.
    control=real_directory(aosp/'.repo')
    gitdir=control/'projects'/(path+'.git')
    args=('git','--git-dir='+str(gitdir))
    objects=Path(guard.run(aosp,*args,'rev-parse','--path-format=absolute','--git-path','objects').decode().strip()).resolve(strict=True)
    if not objects.is_dir() or not objects.is_relative_to(control):
        raise ValueError('candidate object directory escapes Repo control')
    # Verify all missing object sizes before writing any of this project.
    sizes,donor_missing=object_report(guard,worktree,('git',),missing,allow_missing=True,boundary=donor)
    if set(sizes)|set(donor_missing)!=set(missing) or set(sizes)&set(donor_missing):
        raise ValueError('incomplete retained Git object inventory')
    file_paths={}
    if donor_missing:
        print('RETAINED_GIT_DONOR_OBJECTS_MISSING path='+path+' count='+str(len(donor_missing))+' first='+donor_missing[0],flush=True)
        file_paths=pinned_regular_paths(guard,aosp,args,revision,donor_missing)
        # Prove all missing representations before any candidate write.
        # Keep only lengths, not an unbounded aggregate of file data.
        proven=sum(sizes.values())
        for oid,parts in file_paths.items():
            data=pinned_donor_file(guard,worktree,parts,oid,donor_root=donor)
            sizes[oid]=len(data)
            proven+=len(data)
            if proven>remaining_bytes:
                raise ValueError('missing pinned Git blob aggregate reservation exceeded')
        print('RETAINED_PINNED_CHECKOUT_BLOB_PROOF_PASS path='+path+' count='+str(len(file_paths)),flush=True)
    if any(size>64*1024**2 for size in sizes.values()):
        raise ValueError('individual retained blob exceeds 64MiB import bound')
    total=sum(sizes.values())
    if total>remaining_bytes:
        raise ValueError('missing pinned Git blob aggregate reservation exceeded')
    import shutil
    if shutil.disk_usage(objects).free<total+4096*len(sizes)+1024**2:
        raise ValueError('insufficient candidate Git object space')
    for oid,size in sizes.items():
        # Size bound before read; Git SHA-1 includes the blob type and length.
        data=(pinned_donor_file(guard,worktree,file_paths[oid],oid,donor_root=donor,expected_size=size) if oid in file_paths else
              guard.git(worktree,'cat-file','blob',oid,cap=size))
        if len(data)!=size or hashlib.sha1(b'blob '+str(size).encode()+b'\0'+data).hexdigest()!=oid:
            raise ValueError('retained blob content identity mismatch')
        # Git's content-addressed write does not replace a different object.
        written=guard.run(aosp,*args,'hash-object','-t','blob','-w','--stdin',
                          cap=128,input_bytes=data).decode().strip()
        if written!=oid:
            raise ValueError('candidate blob publication identity mismatch')
        copied=guard.run(aosp,*args,'cat-file','blob',oid,cap=size)
        if copied!=data:
            raise ValueError('candidate blob readback differs')
    after,absent=required_blobs(guard,aosp,path,revision)
    if absent or set(after)!=set(found)|set(sizes) or any(after[k]!=v for k,v in (found|sizes).items()):
        raise ValueError('candidate pinned blob set differs after delivery')
    print('RETAINED_GIT_BLOB_DELIVERY_PASS path='+path+' objects='+str(len(sizes))+' bytes='+str(total),flush=True)
    return total


def sync_local(guard,aosp,launcher,paths=()):
    """Use the same actual local-only transport for full and scoped runs."""
    real_directory(aosp)
    if launcher != aosp/'.repo/repo/repo' or launcher.is_symlink() or not launcher.is_file():
        raise ValueError('unexpected Repo launcher')
    for name in paths:
        if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9_./+-]+',name) or any(p in ('','.','..') for p in name.split('/')):
            raise ValueError('invalid local sync project path')
    guard.run(aosp,sys.executable,'-B',str(launcher),'sync','--local-only',
              '--no-manifest-update','--detach','--fail-fast','-j','4',*paths)


def qualify_scoped_sync(aosp,kernarium,repo_revision,repo_tree,path,seconds):
    """Real scoped checkout from pre-fetched public pinned Git objects.

    This does not admit an incomplete tree for production preparation.
    """
    guard=Guard(seconds,1)
    real_directory(aosp)
    real_directory(kernarium)
    check_git_root(guard,kernarium,kernarium,KERNARIUM)
    control=real_directory(aosp/'.repo')
    manifests=real_directory(control/'manifests')
    code=real_directory(control/'repo')
    check_git_root(guard,manifests,control,MANIFEST_COMMIT,MANIFEST_TREE)
    check_git_root(guard,code,control,repo_revision,repo_tree)
    verify_manifest_entry(guard,control,manifests)
    expected=pins(read_bounded_file(kernarium/'android/lineage-24/metadata/base-manifest.xml',CAP))
    if path not in expected:
        raise ValueError('scoped project not in independent manifest')
    target=aosp/path
    if target.exists() or target.is_symlink():
        raise ValueError('qualification requires not-yet-checked-out project')
    _,missing=required_blobs(guard,aosp,path,expected[path])
    if missing:
        raise ValueError('pinned checkout objects absent before local-only sync')
    sync_local(guard,aosp,code/'repo',(path,))
    if verify_projects(aosp,{path:expected[path]},timeout=guard.remaining())!=1:
        raise ValueError('actual local sync project not verified')
    if guard.git(target,'status','--porcelain','--untracked-files=normal'):
        raise ValueError('local-only checkout dirty')
    print('ACTUAL_PINNED_REPO_LOCAL_ONLY_SYNC_PASS path='+path+' revision='+expected[path],flush=True)


def _project_batches(guard,items,operation):
    """At most four read-only checks, with a barrier before any caller writes.

    Never schedule the entire manifest. Each subprocess retains the same
    absolute Guard deadline. No new batch starts until the caller finishes
    processing the previous one. Workers must not alter the Guard's shared
    payload counters, Git configuration or any project object store.
    """
    from concurrent.futures import ThreadPoolExecutor
    entries=list(items)
    with ThreadPoolExecutor(max_workers=4) as executor:
        for offset in range(0,len(entries),4):
            guard.remaining()
            result=list(executor.map(operation,entries[offset:offset+4]))
            guard.remaining()
            yield result


# The recovered pack is an independent, immutable build input. It cannot
# fit in the compact changed layer, even when none of its blobs are loose.
V5_PATH = 'prebuilts/build-tools'
V5_REV = '9b6c8c6a2f582a9d7817fd8275c8014959c60cc4'
V5_TREE = 'ea52996a4beaea187e897b10ce36bcb913b92e02'
V5_PACK = 'pack-9ca76c8fd271299407a184fc5c6dfbc2a8cd6a2c'
V5_FILES = {
    V5_PACK+'.idx': (75552, '4ba42320d92e248318b3660a35a0430f71a08b7e5343109c233dc08b1c0a815e'),
    V5_PACK+'.pack': (400215705, '4215334222199a44bb43d376c3ec060464aded4dac8fec498be68fbe0626dbf0'),
}
V5_INVENTORY = 'ec4bd373f8478dca24f4c2d6eeacfdb74c535d3662b5cab97897c021f642983e'


def verify_pack_input(guard, objects):
    real_directory(objects)
    pack = real_directory(objects/'pack')
    if set(objects.iterdir()) != {pack} or {p.name for p in pack.iterdir()} != set(V5_FILES):
        raise ValueError('unexpected additional objects, configuration or alternate')
    for name, (size, digest) in V5_FILES.items():
        p = pack/name
        if p.is_symlink() or not p.is_file() or p.stat().st_size != size:
            raise ValueError('unexpected pack input')
        h = hashlib.sha256()
        with p.open('rb') as stream:
            while chunk := stream.read(1024**2):
                guard.remaining()
                h.update(chunk)
        if h.hexdigest() != digest:
            raise ValueError('pack or index changed')


def _attach_verified_pack(guard, aosp, objects):
    # Only inside a private candidate. No remote changes or worktree resets.
    real_directory(aosp)
    control = real_directory(aosp/'.repo')
    project = real_directory(aosp/V5_PATH)
    gitdir = real_directory(control/'projects'/(V5_PATH+'.git'))
    if (objects.is_relative_to(aosp) or aosp.is_relative_to(objects)
            or any(x in str(objects) for x in ('\n', '\r', ':'))):
        raise ValueError('alternate overlaps the worktree or has an unsafe name')
    lines = guard.git(project, 'rev-parse', '--path-format=absolute', '--show-toplevel',
                      '--absolute-git-dir', '--git-common-dir', 'HEAD', 'HEAD^{tree}').decode().splitlines()
    if lines != [str(project), str(gitdir), str(gitdir), V5_REV, V5_TREE]:
        raise ValueError('unexpected build-tools checkout')
    own = (gitdir/'objects').resolve(strict=True)
    shared = control/'project-objects/platform/prebuilts/build-tools.git/objects'
    if own not in (gitdir/'objects', shared) or not own.is_relative_to(control):
        raise ValueError('redirected project object store')
    real_directory(own)
    info = real_directory(own/'info')
    link = info/'alternates'
    if link.exists() or link.is_symlink() or (info/'http-alternates').is_symlink() or (info/'http-alternates').exists():
        raise ValueError('refusing to change a preexisting alternate')
    verify_pack_input(guard, objects)
    data = os.fsencode(objects)+b'\n'
    out = link.open('xb')
    identity = os.fstat(out.fileno())
    complete = False
    try:
        with out:
            out.write(data)
        complete = True
        found, missing = required_blobs(guard, aosp, V5_PATH, V5_REV)
        seal = hashlib.sha256(('\n'.join(sorted(found))+'\n').encode()).hexdigest()
        if missing or len(found)!=2490 or sum(found.values())!=1080927065 or seal!=V5_INVENTORY:
            raise ValueError('incomplete or changed project inventory')
        print('V5_PROJECT_INPUT_PASS objects=2490 missing=0 loose_import_bytes=0',flush=True)
        yield
    finally:
        if not os.path.samestat(identity, link.lstat()) or (complete and link.read_bytes()!=data):
            raise ValueError('alternate was replaced, reject entire candidate')
        link.unlink()
    guard.remaining()


def build_tools_input(guard, aosp, objects):
    from contextlib import contextmanager
    real_directory(objects)
    if not os.statvfs(objects).f_flag & os.ST_RDONLY:
        raise ValueError('immutable build-tools input mount required')
    return contextmanager(_attach_verified_pack)(guard, aosp, objects)


def verify_pinned_inventory(guard,aosp,expected,*,payload_root,source_layout,max_git_bytes):
    """Read every pinned tree; only missing-object delivery remains serial."""
    from contextlib import closing
    if type(max_git_bytes) is not int or not 0<=max_git_bytes<=1024**3:
        raise ValueError('invalid aggregate Git object reservation')
    def inspect(item):
        path,revision=item
        _,missing=required_blobs(guard,aosp,path,revision)
        # Discard the potentially large report within the worker. The
        # existing delivery function independently inventories missing
        # objects again before any write, including shared object stores.
        return path,revision,bool(missing)
    imported=0
    with closing(_project_batches(guard,expected.items(),inspect)) as batches:
        for batch in batches:
            for path,revision,missing in batch:
                guard.remaining()
                if not missing:
                    continue
                if source_layout!='retained-worktree' or payload_root is None:
                    raise ValueError('pinned checkout objects absent: '+path)
                delivered=deliver_missing_blobs(guard,aosp,payload_root,path,revision,max_git_bytes-imported)
                if type(delivered) is not int or not 0<=delivered<=max_git_bytes-imported:
                    raise ValueError('missing pinned Git blob aggregate reservation exceeded')
                imported+=delivered
    guard.remaining()
    return imported


def verify_clean_worktrees(guard,aosp,expected):
    """Retain exact porcelain/status semantics; optional Git locks are off."""
    from contextlib import closing
    def inspect(path):
        if guard.git(aosp/path,'status','--porcelain','--untracked-files=normal'):
            raise ValueError('dirty source project: '+path)
        return path
    with closing(_project_batches(guard,expected,inspect)) as batches:
        for _ in batches:
            guard.remaining()
    guard.remaining()


def verify_all_project_lfs(guard,aosp,expected,*,payload_root,source_layout):
    """Bound discovery to four readers; reserve and materialize serially.

    All readers finish before any Git LFS config, object store or worktree
    changes. Each reader has isolated counters but the original absolute
    deadline and identical Git environment. No discovery-based skip:
    every pinned project, including those without .lfsconfig, is scanned.
    """
    from contextlib import closing
    def inspect(path):
        guard.remaining()
        reader=Guard(1,guard.limit)
        reader.deadline=guard.deadline
        reader.env=guard.env.copy()
        project=aosp/path
        entries=lfs_entries(reader,project)
        if reader.files!=0 or reader.bytes!=sum(size for _,_,size in entries):
            raise ValueError('LFS discovery accounting differs')
        return project,entries,reader.bytes
    with closing(_project_batches(guard,expected,inspect)) as batches:
        for batch in batches:
            guard.remaining()
            total=sum(count for _,_,count in batch)
            if guard.bytes+total>guard.limit:
                raise ValueError('LFS payload reservation exceeded')
            guard.bytes+=total
            for project,entries,_ in batch:
                guard.remaining()
                _verify_discovered_lfs(guard,project,entries,materialize=True,
                    payload_root=payload_root,boundary=aosp,source_layout=source_layout)
    guard.remaining()


def offline_sync(aosp,kernarium,repo_revision,repo_tree,seconds,max_lfs_bytes,*,payload_root=None,source_layout='sealed',max_git_bytes=0):
    guard=Guard(seconds,max_lfs_bytes)
    real_directory(aosp)
    real_directory(kernarium)
    check_git_root(guard,kernarium,kernarium,KERNARIUM)
    control=real_directory(aosp/'.repo')
    manifests=real_directory(control/'manifests')
    code=real_directory(control/'repo')
    check_git_root(guard,manifests,control,MANIFEST_COMMIT,MANIFEST_TREE)
    check_git_root(guard,code,control,repo_revision,repo_tree)
    verify_manifest_entry(guard,control,manifests)
    launcher=code/'repo'
    if launcher.is_symlink() or not launcher.is_file():
        raise ValueError('pinned Repo launcher absent')
    base=kernarium/'android/lineage-24/metadata/base-manifest.xml'
    expected=pins(read_bounded_file(base,CAP))
    # Verify exact original rendered pin manifest, publish only into the
    # disposable initialized candidate; never regenerate existing mismatches.
    local=control/'local_manifests'
    if local.exists() or local.is_symlink():
        real_directory(local)
    else:
        local.mkdir(mode=0o700)
    pin=local/'pin.xml'
    with tempfile.TemporaryDirectory(prefix='.pin-render-',dir=control) as temp:
        generated=Path(temp)/'pin.xml'
        guard.run(kernarium,sys.executable,'-B',str(kernarium/'android/lineage-24/tools/render-pin-manifest.py'),
                  '--base-manifest',str(base),'--output',str(generated))
        desired=read_bounded_file(generated,CAP)
        if pin.exists() or pin.is_symlink():
            if read_bounded_file(pin,CAP)!=desired:
                raise ValueError('existing local pin manifest differs')
        else:
            os.link(generated,pin,follow_symlinks=False)
    # Other local manifest fragments could change project remotes or copy/link
    # rules without changing a HEAD. Reject rather than infer equivalence.
    if set(local.iterdir())!={pin}:
        raise ValueError('unreviewed local manifest fragments')
    def repo(*args):
        return guard.run(aosp,sys.executable,'-B',str(launcher),*args)
    current=manifest_map(repo('manifest'))
    if set(current)!=set(expected):
        raise ValueError('effective Repo project set differs')
    # Pre-sync check ensures no absent or redirected checkout, including
    # exact pinned commit objects. The initial snapshot is never mutated.
    verify_projects(aosp,expected,timeout=min(1800,guard.remaining()))
    # Object availability precedes worktree status, which itself can need
    # missing blobs. Only bounded reads overlap; donor writes stay serial.
    imported=verify_pinned_inventory(guard,aosp,expected,payload_root=payload_root,
        source_layout=source_layout,max_git_bytes=max_git_bytes)
    print('OFFLINE_RETAINED_GIT_BYTES_DELIVERED='+str(imported),flush=True)
    # Check every original project before local sync. No forced checkout.
    verify_clean_worktrees(guard,aosp,expected)
    print('OFFLINE_EXISTING_REPO_CONTROL_AND_BASE_PINS_PASS',flush=True)
    sync_local(guard,aosp,launcher)
    if manifest_map(repo('manifest','-r'))!=expected:
        raise ValueError('post-sync pinned manifest differs')
    verify_projects(aosp,expected,timeout=min(1800,guard.remaining()))
    print('OFFLINE_REAL_REPO_LOCAL_SYNC_AND_PINS_PASS',flush=True)
    # Scan every pinned project, preserving serial materialization and
    # exact pointer/object/payload checks within the original deadline.
    verify_all_project_lfs(guard,aosp,expected,payload_root=payload_root,source_layout=source_layout)
    guard.run(kernarium,'sh',str(kernarium/'android/lineage-24/build/preflight.sh'),
              '--aosp-source',str(aosp),'--source-only')
    print('OFFLINE_LFS_FILES_VERIFIED='+str(guard.files),flush=True)
    print('OFFLINE_LFS_BYTES_VERIFIED='+str(guard.bytes),flush=True)
    print('OFFLINE_CONTROL_SYNC_LFS_AND_ORIGINAL_PREFLIGHT_PASS; NO_PREPARED_MARKER',flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--aosp',type=Path)
    p.add_argument('--kernarium',type=Path)
    p.add_argument('--repo-revision')
    p.add_argument('--repo-tree')
    p.add_argument('--initialize-control',action='store_true')
    p.add_argument('--repo-source',type=Path)
    p.add_argument('--manifest-source',type=Path)
    p.add_argument('--lfs-project',type=Path)
    p.add_argument('--project-revision')
    p.add_argument('--check-only',action='store_true')
    p.add_argument('--lfs-payloads',type=Path)
    p.add_argument('--lfs-source-layout',choices=('sealed','retained-worktree'),default='sealed')
    p.add_argument('--seconds',type=int,required=True)
    p.add_argument('--max-lfs-bytes',type=int,required=True)
    p.add_argument('--max-git-bytes',type=int,default=0)
    a=p.parse_args()
    if a.initialize_control and all((a.aosp,a.kernarium,a.repo_source,a.manifest_source,a.repo_revision,a.repo_tree)) and not any((a.lfs_project,a.project_revision,a.check_only)):
        initialize_control(a.aosp,a.kernarium,a.repo_source,a.manifest_source,a.repo_revision,a.repo_tree,a.seconds)
    elif not a.initialize_control and a.lfs_project is not None and a.project_revision and not any((a.aosp,a.kernarium,a.repo_revision,a.repo_tree,a.repo_source,a.manifest_source)):
        guard=Guard(a.seconds,a.max_lfs_bytes)
        check_git_root(guard,a.lfs_project,a.lfs_project,a.project_revision)
        if not verify_lfs(guard,a.lfs_project,materialize=not a.check_only,payload_root=a.lfs_payloads,boundary=a.lfs_project,source_layout=a.lfs_source_layout):
            raise ValueError('expected actual LFS files absent')
        print('ACTUAL_LFS_PAYLOAD_VERIFIED files='+str(guard.files)+' bytes='+str(guard.bytes),flush=True)
    elif not a.initialize_control and all((a.aosp,a.kernarium,a.repo_revision,a.repo_tree)) and not any((a.lfs_project,a.project_revision,a.check_only,a.repo_source,a.manifest_source)):
        offline_sync(a.aosp,a.kernarium,a.repo_revision,a.repo_tree,a.seconds,a.max_lfs_bytes,payload_root=a.lfs_payloads,source_layout=a.lfs_source_layout,max_git_bytes=a.max_git_bytes)
    else:
        p.error('choose offline control initialization, full initialized candidate sync or single-project LFS verification')
