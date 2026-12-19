"""Exercise the sealed V5 reader with a local Android 17 android-crates-io checkout.

Run with python3 -B tools/verify_v5_rust_db.py /path/to/android-crates-io.
The source is read only. All changes are in a disposable local clone.
"""
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def qualify(source, root):
    sys.path.insert(0, str(root / 'guest'))
    import modal_offline_repo as reader
    import modal_v5_compile as compiler

    assert Path(reader.__file__).parent == root / 'guest'
    guard = reader.Guard(120, 2**24)
    candidate = root / 'candidate'
    project = candidate / compiler.RUST_PROJECT
    project.parent.mkdir(parents=True)
    # Only the local clone may use the file protocol. All checks use Guard.
    subprocess.run(['git', 'clone', '--no-local', '--no-checkout', '--depth=1',
                    str(source), str(project)], check=True, timeout=30,
                   env=guard.env | {'GIT_ALLOW_PROTOCOL': 'file'})

    def git(*args):
        return guard.git(project, *args)

    git('checkout', '-q', '--detach', compiler.RUST_REV)
    name = compiler.RUST_DB
    db = project / name
    pointer = db.read_bytes()
    assert reader.lfs_entries(guard, project) == [(name, compiler.RUST_OID, 1803816)]
    assert reader.lfs_entries(reader.Guard(30, 2**24), project, root) == [
        (name, compiler.RUST_OID, 1803816)]
    donor = root / 'empty'
    donor.mkdir()

    def discover():
        check = reader.Guard(30, 1)
        reader.verify_all_project_lfs(check, candidate, [str(compiler.RUST_PROJECT)],
                                      payload_root=donor, source_layout='retained-worktree')
        assert (check.files, check.bytes) == (0, 0)
        assert reader.verify_lfs(check, project, materialize=False, boundary=candidate) == 0
        assert (check.files, check.bytes) == (0, 0)

    def reject(reason):
        try:
            discover()
        except ValueError as exc:
            if str(exc) != reason:
                raise
        else:
            raise AssertionError('accepted ' + reason)

    discover()
    assert db.read_bytes() == pointer and not git('status', '--porcelain')
    print('PINNED_ANDROID_17_DISCOVERY_AND_RESTORED_CHECK_PASS')
    db.write_bytes(pointer[:-1] + b'!')
    reject('Rust database worktree differs')
    db.unlink()
    (root / 'copy').write_bytes(pointer)
    db.symlink_to(root / 'copy')
    reject('Rust database worktree differs')
    db.unlink()
    db.write_bytes(pointer)
    git('update-index', '--chmod=+x', name)
    reject('Rust database index differs')
    git('reset', '-q', 'HEAD', '--', name)
    attr = project / '.gitattributes'
    attr.write_text(name + ' filter=lfs\n')
    reject('Rust database filter differs')
    git('add', '.gitattributes')
    attr.unlink()
    reject('Rust database filter differs')
    git('reset', '-q', 'HEAD', '--', '.gitattributes')
    git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
        'commit', '-q', '--allow-empty', '-m', 'different revision')
    reject('Rust project revision differs')
    print('CORRUPTION_REDIRECT_INDEX_BOTH_FILTER_VIEWS_AND_REVISION_REFUSED')

    # An actual LFS file at the same relative filename in a different project
    # must still consume its reservation and require the media.
    other = candidate / 'other'
    project.rename(other)
    project = other
    git('lfs', 'install', '--local')
    (project / '.gitattributes').write_text(name + ' filter=lfs diff=lfs merge=lfs -text\n')
    git('add', '.gitattributes')
    git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
        'commit', '-q', '-m', 'track database')
    check = reader.Guard(30, 1803816)
    try:
        reader.verify_lfs(check, project, materialize=True, boundary=candidate,
                          payload_root=donor)
    except FileNotFoundError as exc:
        assert Path(exc.filename) == donor / compiler.RUST_OID
    else:
        raise AssertionError('missing LFS payload accepted')
    assert check.bytes == 1803816
    print('REAL_LFS_RESERVATION_AND_MISSING_PAYLOAD_REFUSAL_PASS')


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('verification requires assertions')
    if len(sys.argv) == 2:
        from andarium_v5_stage import compiler_bundle
        files, _, _ = compiler_bundle(HERE)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / 'guest').mkdir()
            for filename, data in files.items():
                (root / 'guest' / filename).write_bytes(data)
            subprocess.run([sys.executable, '-I', '-S', '-B', __file__,
                            str(Path(sys.argv[1]).resolve(strict=True)), str(root)],
                           check=True, timeout=160)
    else:
        qualify(Path(sys.argv[1]), Path(sys.argv[2]))
