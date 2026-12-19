"""Exercise the private guest reader against Git LFS in a networkless namespace."""
from contextlib import contextmanager
import hashlib
import importlib.util
import os
from pathlib import Path
import socket
import sys

HERE = Path(__file__).resolve().parent
BLOB = 'fff4f96e728f3c473cbb3f983665d188cffefb0e'
PROJECT = Path('external/guest')
NAME = 'producer.py'


def rejected(call, reason):
    try:
        call()
    except ValueError as e:
        if str(e) == reason:
            return
        raise
    raise AssertionError('missing refusal')


def qualify(root):
    # Reload in the exact namespace used on the compiler, including the
    # sealed edits. The old reader is separately loaded for comparison.
    guest = root/'guest'
    sys.path.insert(0, str(guest))
    import modal_offline_repo as reader
    from modal_changed_layer import readonly_mount, run
    assert Path(reader.__file__).parent == guest
    spec = importlib.util.spec_from_file_location('old_reader', HERE/'modal_offline_repo.py')
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    candidate, donor = root/'candidate', root/'donor'
    project = candidate/PROJECT
    project.mkdir(parents=True)
    (donor/PROJECT).mkdir(parents=True)
    guard = reader.Guard(105, 2**20)
    data = guard.git(HERE.parent, '-c', 'safe.directory='+str(HERE.parent), 'cat-file', 'blob', BLOB)
    oid = hashlib.sha256(data).hexdigest()
    work = project/NAME
    def git(*args):
        return guard.git(project, *args)
    git('init', '-q')
    git('lfs', 'install', '--local')
    git('lfs', 'track', NAME)
    work.write_bytes(data)
    git('add', '.gitattributes', NAME)
    git('-c','user.name=Test','-c','user.email=test@invalid.example','commit','-q','-m','pin')
    head = git('rev-parse', 'HEAD')
    pointer = git('cat-file', 'blob', 'HEAD:'+NAME)
    assert pointer == f'version https://git-lfs.github.com/spec/v1\noid sha256:{oid}\nsize {len(data)}\n'.encode()
    suffix = Path('lfs/objects')/oid[:2]/oid[2:4]/oid
    target = project/'.git'/suffix
    media = donor/'.repo/projects'/('external/guest.git')/suffix
    media.parent.mkdir(parents=True)
    target.rename(media)
    work.write_bytes(pointer)
    retained = donor/PROJECT/NAME
    retained.write_bytes(pointer)
    entries = reader.lfs_entries(guard, project)
    assert entries == [(NAME,oid,len(data))]
    def install(module=reader):
        module.install_local_lfs(guard,project,candidate,donor,entries,source_layout='retained-worktree')
    @contextmanager
    def readonly():
        run(guard.deadline,'mount','--bind',str(donor),str(donor))
        try:
            run(guard.deadline,'mount','-o','remount,bind,ro',str(donor))
            key = readonly_mount(donor)
            yield
            assert key == readonly_mount(donor)
        finally:
            run(guard.deadline,'umount',str(donor))
    def clean():
        assert not target.exists() and not list(target.parent.glob('.andarium-lfs-*'))
    rejected(install,'retained source donor must be a read-only filesystem')
    with readonly():
        rejected(lambda:install(old),'LFS object size or type mismatch')
        clean()
        print('OLD_READER_REJECTS_POINTER_DESPITE_VALID_MEDIA')
    media.unlink()
    with readonly():
        rejected(install,'LFS object size or type mismatch')
        clean()
    retained.write_bytes(data)
    media.symlink_to(retained)
    with readonly():
        rejected(install,'redirected retained LFS source')
        clean()
    media.unlink()
    corrupt = bytes([data[0]^1])+data[1:]
    media.write_bytes(corrupt)
    with readonly():
        rejected(install,'LFS object digest or stability mismatch')
        clean()
    media.write_bytes(data[:-1])
    with readonly():
        rejected(install,'LFS object size or type mismatch')
        clean()
    print('WRITABLE_DONOR_POINTER_SYMLINK_CORRUPTION_TRUNCATION_REFUSED')
    media.unlink()
    with readonly():
        install()
        assert target.read_bytes()==data
    target.write_bytes(corrupt)
    media.write_bytes(data)
    retained.write_bytes(pointer)
    with readonly():
        rejected(install,'LFS object digest or stability mismatch')
        assert target.read_bytes()==corrupt
    target.unlink()
    print('ABSENT_MEDIA_WORKTREE_PASS_AND_NO_OVERWRITE_PASS')
    with readonly():
        check = reader.Guard(20,len(data))
        check.deadline = min(check.deadline,guard.deadline)
        reader.verify_all_project_lfs(check,candidate,[str(PROJECT)],payload_root=donor,
                                      source_layout='retained-worktree')
        assert (check.files,check.bytes)==(1,len(data))
        assert media.read_bytes()==data and retained.read_bytes()==pointer
        assert target.read_bytes()==work.read_bytes()==data
        assert git('rev-parse','HEAD')==head and not git('status','--porcelain')
        git('lfs','fsck','--objects','--pointers','HEAD')
    print('RETAINED_MEDIA_MATERIALIZED_FSCK_HEAD_DONOR_AND_ACCOUNTING_PASS',len(data),oid)


if __name__ == '__main__':
    root = Path(sys.argv[1])
    assert os.geteuid()==0 and os.environ.get('RUNNER_ENVIRONMENT')=='github-hosted'
    assert {name for _,name in socket.if_nameindex()}=={'lo'}
    assert root.is_absolute() and root.resolve(strict=True)==root
    if len(sys.argv)==2:
        assert not any(root.iterdir())
        sys.path.insert(0,str(HERE))
        from andarium_v5_stage import compiler_bundle
        files, _, _ = compiler_bundle(HERE)
        (root/'guest').mkdir(mode=0o700)
        for filename, raw in files.items():
            (root/'guest'/filename).write_bytes(raw)
        os.execv(sys.executable,[sys.executable,'-I','-S','-B','-u',__file__,str(root),'guest'])
    qualify(root)
