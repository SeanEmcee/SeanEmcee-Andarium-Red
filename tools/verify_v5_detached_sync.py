"""Observe actual Repo checkout dispatch on the isolated recovered project."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from andarium_v5_stage import compiler_bundle


def test(root, kernel):
    import modal_offline_repo as git
    import modal_v5_compile as compiler
    from modal_existing_input_evidence import pins
    from modal_offline_producer import check_repo_control
    g = git.Guard(120,1)
    launcher = check_repo_control(g,root)
    name = git.V5_PATH
    project = root/name
    base = (kernel/'android/lineage-24/metadata/base-manifest.xml').read_bytes()
    expected = pins(base)
    if [path for path in expected if os.path.lexists(root/path)] != [name]:
        raise ValueError('isolated build-tools checkout required')
    def repo(*args):
        return g.run(root,sys.executable,'-B',str(launcher),*args)
    def reject(fn):
        try:
            fn()
        except (ValueError,RuntimeError):
            return
        raise AssertionError('unsafe checkout accepted')
    selected = {name:git.V5_REV}
    git.check_git_root(g,project,root,git.V5_REV,git.V5_TREE)
    git.verify_clean_worktrees(g,root,selected)
    compiler.verify_detached(g,root,selected)
    reject(lambda:compiler.verify_detached(g,root,{name:git.V5_TREE}))
    reject(lambda:compiler.sync_detached(g,root,launcher,selected))
    reject(lambda:compiler.sync_detached(g,root,launcher,expected,only='external'))
    gd = root/'.repo/projects'/(name+'.git')
    # Only in the disposable single-project checkout, never move HEAD or a ref.
    lock = gd/'index.lock'
    with lock.open('xb') as f:
        try:
            reject(lambda:compiler.verify_detached(g,root,selected))
        finally:
            assert os.path.samestat(os.fstat(f.fileno()),lock.lstat())
            lock.unlink()
    print('WRONG_PIN_PARTIAL_SCOPE_AND_GIT_LOCK_REJECTED')
    trace = root/'.repo/TRACE_FILE'
    assert trace.is_file() and not trace.is_symlink()
    before = repo('manifest')
    extra, _ = compiler.tag_extension(base,before)
    with compiler.temporary_revisions(root,extra):
        assert git.manifest_map(repo('manifest')) == expected
        def observe(fn):
            start = trace.stat().st_size
            fn()
            with trace.open('rb') as stream:
                stream.seek(start)
                data = stream.read(2**20)
            assert 0 < len(data) < 2**20 and b'--local-only' in data
            assert b'--no-interleaved' in data and b'--fail-fast' in data
            return data
        old = observe(lambda:git.sync_local(g,root,launcher,(name,)))
        assert b'git checkout -q '+git.V5_REV.encode()+b' --' in old
        compiler.verify_detached(g,root,selected)
        new = observe(lambda:compiler.sync_detached(g,root,launcher,expected,only=name))
        assert b'git checkout' not in new and b'--detach' not in new
        assert git.manifest_map(repo('manifest'))==expected
        git.check_git_root(g,project,root,git.V5_REV,git.V5_TREE)
        git.verify_clean_worktrees(g,root,selected)
    assert repo('manifest')==before
    print('REPO_TRACE_PRIOR_CHECKOUT_PRESENT_CURRENT_ABSENT')
    print('DETACHED_REVISION_TREE_CLEAN_STATUS_AND_MANIFEST_PRESERVED')


if __name__=='__main__':
    root,kernel=(Path(p).resolve(strict=True) for p in sys.argv[1:])
    files,_,_=compiler_bundle(Path(__file__).parent)
    assert b'sync_detached(guard,aosp,launcher,expected)' in files['modal_offline_repo.py']
    with tempfile.TemporaryDirectory() as tmp:
        for name,data in files.items():
            (Path(tmp)/name).write_bytes(data)
        subprocess.run([sys.executable,'-I','-B','-S','-c',
            'import sys; sys.path[:0]=sys.argv[1:3]; from verify_v5_detached_sync import test,Path; '
            'test(Path(sys.argv[3]),Path(sys.argv[4]))',tmp,str(Path(__file__).resolve().parent),
            str(root),str(kernel)],env={'HOME':tmp,'PATH':os.environ['PATH'],'LANG':'C.UTF-8'},
            check=True,timeout=135)
