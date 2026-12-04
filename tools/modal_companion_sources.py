"""Bounded actual retained companion Git object verification and local staging.

Only two independently pinned source repositories, never the AOSP checkout.
No provider allocation, upload, network Git fallback or original donor writes.
Remote audit downloads only bounded Git object files into disposable CI.
Guest staging uses local file transport and an already bounded changed layer.
"""
import argparse
import importlib.metadata
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
from time import monotonic

from modal_offline_repo import Guard, real_directory, check_git_root
from modal_existing_input_evidence import read_bounded
from modal_dependency_ingress import owner_gate
from modal_vm_qualification import inspect_provider, VOLUME

PINS={
    'producer': ('AndariumRed/.git','9c8ef6179fc2eac39b206f6afdd2beff350aa999',
                 '5184e035443a9f51e3b192e10a35d668710e2c32',256,4992935),
    'Kernarium': ('AndariumRed/.build/Kernarium/.git','fbe12ee72d195f0241c4fc24090a98b259026604',
                  '4bbe785cc473594874a0067b6281aa7c9d81f179',6451,137322226),
}
CAP=512*1024**2
FILE_CAP=256*1024**2
COUNT_CAP=2048
OBJECT=re.compile(r'(?:[0-9a-f]{2}/[0-9a-f]{38}|pack/pack-[0-9a-f]{40}\.(?:pack|idx|promisor))')
HEX=re.compile(rb'[0-9a-f]{40}')


def verify_pin(guard,gitdir,pin):
    real_directory(gitdir)
    _,rev,tree,count,total=pin
    args=('--git-dir='+str(gitdir),)
    if guard.git(gitdir,*args,'rev-parse',rev+'^{tree}',cap=128).strip()!=tree.encode():
        raise ValueError('independent companion tree mismatch')
    raw=guard.git(gitdir,*args,'ls-tree','-r','-l','-z','--full-tree',rev)
    rows=[x for x in raw.split(b'\0') if x]
    logical=0
    seen=set()
    for row in rows:
        metadata,sep,path=row.partition(b'\t')
        fields=metadata.split()
        if (not sep or len(fields)!=4 or fields[1]!=b'blob' or
            not HEX.fullmatch(fields[2]) or not fields[3].isdigit() or
            not path or path in seen or path.startswith(b'/') or
            any(x in (b'',b'.',b'..') for x in path.split(b'/'))):
            raise ValueError('unexpected companion tree entry')
        seen.add(path)
        logical+=int(fields[3])
    if len(rows)!=count or logical!=total:
        raise ValueError('independent companion tree count/size differs')
    return count,logical


def stage_one(guard,gitdir,dest,pin):
    real_directory(gitdir)
    real_directory(dest.parent)
    if not os.statvfs(gitdir).f_flag & os.ST_RDONLY:
        raise ValueError('companion Git donor must be read-only')
    if gitdir.is_relative_to(dest) or dest.is_relative_to(gitdir):
        raise ValueError('companion donor overlaps destination')
    if (gitdir/'objects/info/alternates').exists() or (gitdir/'objects/info/alternates').is_symlink():
        raise ValueError('external companion object alternates forbidden')
    count,logical=verify_pin(guard,gitdir,pin)
    _,rev,tree,_,_=pin
    if dest.exists() or dest.is_symlink():
        raise FileExistsError('companion destination exists')
    if os.statvfs(dest.parent).f_bavail*os.statvfs(dest.parent).f_frsize<CAP:
        raise ValueError('companion staging reserve missing')
    dest.mkdir(mode=0o700)
    guard.git(dest,'init','--template=')
    old=guard.env['GIT_ALLOW_PROTOCOL']
    try:
        guard.env['GIT_ALLOW_PROTOCOL']='file'
        guard.git(dest,'-c','core.hooksPath=/dev/null','-c','fetch.fsckObjects=true',
                  'fetch','--depth=1','--no-tags','--no-recurse-submodules',gitdir.as_uri(),rev)
    finally:
        guard.env['GIT_ALLOW_PROTOCOL']=old
    guard.git(dest,'-c','core.hooksPath=/dev/null','checkout','--detach','FETCH_HEAD')
    check_git_root(guard,dest,dest,rev,tree)
    # The shallow Git checkout must contain no unrelated worktree or object
    # history beyond the bounded fixed layer. Size is verified before use.
    bytes_used=0
    for root,dirs,files in os.walk(dest,followlinks=False):
        for name in files:
            st=(Path(root)/name).lstat()
            bytes_used+=st.st_size
            if bytes_used>CAP:
                raise ValueError('companion checkout exceeds byte reservation')
        guard.remaining()
    print('ACTUAL_COMPANION_LOCAL_STAGE_PASS name='+dest.name+' blobs='+str(count)+
          ' tracked_bytes='+str(logical)+' staged_bytes='+str(bytes_used),flush=True)
    return bytes_used


def stage_retained(donor,companions,deadline):
    real_directory(donor)
    real_directory(companions)
    if not os.statvfs(donor).f_flag & os.ST_RDONLY:
        raise ValueError('retained source mount must be read-only')
    stage_retained_paths({name:donor/pin[0] for name,pin in PINS.items()},
                         companions,deadline)


def stage_retained_paths(gitdirs,companions,deadline):
    """Admit exact independent read-only Git donor views, not a Volume root."""
    from modal_changed_layer import nonoverlap, remaining
    if type(gitdirs) is not dict or set(gitdirs)!=set(PINS):
        raise ValueError('both exact companion Git donors required')
    real_directory(companions)
    for path in gitdirs.values():
        real_directory(path)
        if not os.statvfs(path).f_flag & os.ST_RDONLY:
            raise ValueError('companion Git donor must be read-only')
    nonoverlap(companions,*gitdirs.values())
    guard=Guard(max(1,int(remaining(deadline))),1)
    total=0
    for name,pin in PINS.items():
        total+=stage_one(guard,gitdirs[name],companions/name,pin)
        if total>CAP:
            raise ValueError('aggregate companion checkout reservation exceeded')
        remaining(deadline)
    print('ACTUAL_BOTH_COMPANIONS_STAGED_BYTES='+str(total),flush=True)


def audit_remote(dest,evidence,seconds):
    """Recover actual retained object files, not a new upstream clone."""
    import modal
    from modal.exception import NotFoundError
    from decimal import Decimal
    guard=Guard(seconds,1)
    owner_gate(evidence,guard.deadline)
    if importlib.metadata.version('modal')!='1.6.4':
        raise ValueError('SDK drift')
    w=modal.Workspace.from_context()
    w.hydrate()
    if w.name!='seanemcee':
        raise ValueError('workspace scope changed')
    inspect_provider(modal)
    if __import__('json').loads(subprocess.check_output(['modal','container','list','--env','main','--json'],timeout=min(30,guard.remaining()),text=True))!=[]:
        raise ValueError('active containers; readback admission blocked')
    s=w.billing.summary(cycle='2026-12')
    if any(type(v) is not Decimal or not v.is_finite() for v in (s.metered_cost,s.billed_cost)) or s.billed_cost!=0 or s.metered_cost<0 or max(s.metered_cost,Decimal('1.61507752'))+7>30:
        raise ValueError('authenticated spending gate failed')
    vol=modal.Volume.from_name(VOLUME,environment_name='main',create_if_missing=False)
    plans={}
    total=0
    nfiles=0
    # Inventory both complete object stores before requesting any payload.
    # Only loose objects and pack/index/promisor files are admitted. Ignore
    # acceleration metadata; refuse alternates and any unknown entry.
    for name,pin in PINS.items():
        gitdir=pin[0]
        prefix=gitdir+'/objects/'
        rows={}
        entries=0
        for item in vol.iterdir(prefix,recursive=True):
            guard.remaining()
            entries+=1
            if entries>COUNT_CAP+300:
                raise ValueError('retained Git inventory exceeds entry cap')
            path=item.path.lstrip('/')
            if not path.startswith(prefix):
                raise ValueError('retained Git object escaped inventory scope')
            relative=path[len(prefix):]
            if item.type.name in ('DIRECTORY','DIR'):
                if not re.fullmatch(r'(?:[0-9a-f]{2}|pack|info)',relative):
                    raise ValueError('unexpected retained object directory')
                continue
            if relative in ('info/commit-graph','info/packs','pack/multi-pack-index'):
                continue
            if item.type.name!='FILE' or not OBJECT.fullmatch(relative) or relative in rows:
                raise ValueError('unsupported retained Git object: '+relative)
            if type(item.size) is not int or not 0<item.size<=FILE_CAP:
                raise ValueError('retained Git object size exceeds cap')
            total+=item.size
            nfiles+=1
            if total>CAP or nfiles>COUNT_CAP:
                raise ValueError('aggregate retained Git readback bound exceeded')
            rows[relative]=item.size
        if not rows:
            raise ValueError('no retained companion Git objects')
        for key in rows:
            if key.endswith('.pack') and key[:-5]+'.idx' not in rows:
                raise ValueError('retained pack lacks index')
            if key.endswith('.idx') and key[:-4]+'.pack' not in rows:
                raise ValueError('retained index lacks pack')
        plans[name]=rows
        print('RETAINED_COMPANION_OBJECT_INVENTORY name='+name+' files='+str(len(rows))+
              ' bytes='+str(sum(rows.values())),flush=True)
    owner_gate(evidence,guard.deadline)
    real_directory(dest.parent)
    dest.mkdir(mode=0o700)
    for name,pin in PINS.items():
        gitdir=pin[0]
        target=dest/name
        target.mkdir()
        guard.git(target,'init','--bare','--template=')
        for relative,size in plans[name].items():
            guard.remaining()
            local=target/'objects'/relative
            local.parent.mkdir(parents=True,exist_ok=True)
            n=0
            with local.open('xb') as f:
                for b in vol.read_file(gitdir+'/objects/'+relative):
                    guard.remaining()
                    if not isinstance(b,bytes) or len(b)>size-n or f.write(b)!=len(b):
                        raise ValueError('retained Git object size mismatch')
                    n+=len(b)
            if n!=size:
                raise ValueError('incomplete retained Git object')
        try:
            shallow=read_bounded(vol,gitdir+'/shallow',128*1024)
        except (NotFoundError,FileNotFoundError):
            shallow=None
        if shallow is not None:
            if any(not HEX.fullmatch(x) for x in shallow.splitlines()):
                raise ValueError('invalid retained shallow boundary')
            (target/'shallow').write_bytes(shallow)
        # A local reference to an independently pinned *existing* commit
        # makes file transport deterministic. No source provider mutation.
        verify_pin(guard,target,pin)
        guard.git(target,'update-ref','refs/heads/verified-input',pin[1])
        print('ACTUAL_RETAINED_COMPANION_TREE_PRESENT='+name,flush=True)
    print('ACTUAL_RETAINED_COMPANION_OBJECT_READBACK_BYTES='+str(total),flush=True)
    print('NO_PROVIDER_WRITES; NO_VM_ALLOCATION',flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode',choices=('audit','stage-audited'))
    p.add_argument('--root',type=Path,required=True)
    p.add_argument('--destination',type=Path)
    p.add_argument('--owner-evidence',type=Path)
    p.add_argument('--seconds',type=int,required=True)
    a=p.parse_args()
    if a.mode=='audit' and a.owner_evidence and a.owner_evidence.stat().st_size<=4096:
        import json
        audit_remote(a.root,json.loads(a.owner_evidence.read_text()),a.seconds)
    elif a.mode=='stage-audited' and a.destination:
        guard=Guard(a.seconds,1)
        real_directory(a.destination)
        total=0
        for name,pin in PINS.items():
            total+=stage_one(guard,a.root/name,a.destination/name,pin)
            if total>CAP:
                raise ValueError('aggregate companion checkout reservation exceeded')
        print('ACTUAL_RETAINED_COMPANIONS_NETWORK_ISOLATED_STAGE_PASS bytes='+str(total),flush=True)
    else:
        p.error('explicit bounded operation required')
