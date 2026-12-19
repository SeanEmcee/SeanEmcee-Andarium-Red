"""Verify a real project with its original commit and trees and an external pack."""
import hashlib
import os
from pathlib import Path
import shutil
import socket
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import modal_offline_repo as repo

ARCHIVE_SHA = '8d0deca8185a4acfcd7df930f891f64e3d0a1b7162f199f4932c2a2d9a4336e3'
RECEIPT_SHA = '893c830e761a5d530d560829fa7378e3c5fb34a501dc40a19adf857714378597'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unpack(archive, depot):
    with archive.open('rb') as f:
        require(archive.stat().st_size == 400642279 and
                hashlib.file_digest(f, 'sha256').hexdigest() == ARCHIVE_SHA, 'wrong build input')
    pack = depot/'objects/pack'
    pack.mkdir(mode=0o700, parents=True)
    prefix = 'recovered.git/objects/pack/'
    with zipfile.ZipFile(archive) as z:
        require(len(z.infolist()) == 3 and z.getinfo('receipt.json').file_size == 350394 and
                hashlib.sha256(z.read('receipt.json')).hexdigest() == RECEIPT_SHA, 'receipt differs')
        for name, (size, digest) in repo.V5_FILES.items():
            require(z.getinfo(prefix+name).file_size == size, 'unexpected size')
            with z.open(prefix+name) as src, (pack/name).open('xb') as dst:
                shutil.copyfileobj(src, dst, 1024**2)
    repo.verify_pack_input(repo.Guard(30,1), depot/'objects')


def prepare_project(guard, work, objects):
    # Derive commit and trees only from the authenticated Git input.
    # Do not fetch, change the supplied pack or copy a prebuilt checkout.
    reader = work/'reader.git'
    reader.mkdir()
    guard.git(reader, 'init', '--quiet', '--bare', '--template=', '--object-format=sha1')
    (reader/'shallow').write_text(repo.V5_REV+'\n')
    metadata = guard.run(reader, 'git','pack-objects','--stdout','--revs','--filter=blob:none',
                         input_bytes=(repo.V5_REV+'\n').encode(), object_directory=objects,
                         cap=2*1024**2)
    require(int.from_bytes(metadata[8:12], 'big') == 170, 'unexpected metadata inventory')
    root = work/'candidate'
    tree = root/repo.V5_PATH
    gitdir = root/'.repo/projects'/(repo.V5_PATH+'.git')
    gitdir.parent.mkdir(parents=True)
    tree.mkdir(parents=True)
    guard.git(tree, 'init','--quiet','--object-format=sha1','--template=', '--separate-git-dir='+str(gitdir),'.')
    (gitdir/'shallow').write_text(repo.V5_REV+'\n')
    guard.run(tree,'git','index-pack','--stdin', input_bytes=metadata)
    guard.git(tree, 'update-ref','HEAD',repo.V5_REV)
    shared = root/'.repo/project-objects/platform/prebuilts/build-tools.git/objects'
    shared.parent.mkdir(parents=True)
    (gitdir/'objects').rename(shared)
    (gitdir/'objects').symlink_to(os.path.relpath(shared, gitdir),target_is_directory=True)
    return root, tree, shared


def check(work, objects):
    guard = repo.Guard(220,1)
    repo.verify_pack_input(guard, objects)
    root, tree, store = prepare_project(guard, work, objects)
    def inventory():
        return repo.required_blobs(guard, root, repo.V5_PATH, repo.V5_REV)
    found, missing = inventory()
    require(not found and len(missing)==2490, 'expected an isolated tree-only project')
    alt = store/'info/alternates'
    original = {p.relative_to(store):p.stat().st_size for p in store.rglob('*') if p.is_file()}
    def use():
        return repo.build_tools_input(guard,root,objects)
    with use():
        require(repo.verify_pinned_inventory(guard,root,{repo.V5_PATH:repo.V5_REV},
                    payload_root=None,source_layout='sealed',max_git_bytes=0)==0, 'loose import')
        guard.git(tree,'read-tree','-u','-m',repo.V5_REV)
        repo.check_git_root(guard,tree,root,repo.V5_REV,repo.V5_TREE)
        require(hashlib.sha256((tree/'linux-x86/bin/ninja').read_bytes()).hexdigest() ==
                '645edd9a2b0294290c1d8331d4e8698c93625673b01e33ef25b79754badb6ad8', 'Ninja differs')
        try:
            with use():
                raise AssertionError('concurrent reference accepted')
        except ValueError as exc:
            require('preexisting alternate' in str(exc), 'unexpected conflict result')
    require(not alt.exists(), 'temporary alternate leaked')
    try:
        with use():
            repo.verify_clean_worktrees(guard,root,{repo.V5_PATH:repo.V5_REV})
            raise InterruptedError('terminate before publication')
    except InterruptedError:
        require(not alt.exists(), 'failed producer left an alternate')
    require(inventory()==(found,missing), 'initial object visibility changed')
    require({p.relative_to(store):p.stat().st_size for p in store.rglob('*') if p.is_file()}==original,
            'unexpected local object writes')
    repo.verify_pack_input(guard, objects)
    print('PROTECTED_PROJECT_PASS clean_checkout=1 missing_during=0 imported=0 '
          'exclusive=1 interruption_cleanup=1 unchanged_store=1',flush=True)


if __name__ == '__main__':
    require(os.geteuid()!=0 and {n for _,n in socket.if_nameindex()}=={'lo'}, 'isolated job required')
    phase, archive, depot, work = sys.argv[1:]
    if phase == 'stage':
        unpack(Path(archive),Path(depot))
    elif phase == 'check':
        check(Path(work),Path(depot)/'objects')
    else:
        raise ValueError('unknown phase')
