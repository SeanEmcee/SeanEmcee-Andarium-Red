"""Test the sealed local-sync code against a disposable, real build-tools checkout.

Arguments are an isolated initialized Repo workspace containing only the
recovered build-tools checkout, and the independently pinned Kernarium tree.
No network sync, reset, global configuration or environment credentials.
"""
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
    from modal_offline_producer import REPO, check_repo_control
    g = git.Guard(120,1)
    launcher = check_repo_control(g,root)
    name = git.V5_PATH
    project = root/name
    def repo(*args):
        return g.run(root,sys.executable,'-B',str(launcher),*args)
    def reject(func):
        try:
            func()
        except (ValueError,RuntimeError,subprocess.CalledProcessError):
            return
        raise AssertionError('unsafe revision accepted')
    base = (kernel/'android/lineage-24/metadata/base-manifest.xml').read_bytes()
    expected = pins(base)
    # Never run this scoped operation on a full or previously synced candidate.
    if [path for path in expected if os.path.lexists(root/path)]!=[name]:
        raise ValueError('requires the isolated single-project checkout')
    git.check_git_root(g,project,root,git.V5_REV,git.V5_TREE)
    git.verify_clean_worktrees(g,root,{name:git.V5_REV})
    before = repo('manifest')
    extra, tags = compiler.tag_extension(base,before)
    tag, commit = tags[name]
    if compiler.verify_local_tag(g,project,tag,commit):
        raise ValueError('test requires the tagless recovered object store')
    reject(lambda:compiler.tag_extension(base,before.replace(tag.encode(),b'refs/tags/wrong')))
    reject(lambda:compiler.tag_extension(base,before.replace(b'dest="lk_inc.mk"',b'dest="substituted"')))
    reject(lambda:compiler.tag_extension(base+b' ',before))
    # Use private refs and the recovered objects. No update to candidate refs.
    with tempfile.TemporaryDirectory() as tmp:
        target=Path(tmp)
        g.git(target,'init','--quiet','--bare','--template=')
        obj=Path(g.git(project,'rev-parse','--path-format=absolute','--git-path','objects').decode().strip())
        other=Path(g.git(launcher.parent,'rev-parse','--path-format=absolute','--git-path','objects').decode().strip())
        (target/'objects/info/alternates').write_text(''.join(str(o.resolve(strict=True))+'\n' for o in (obj,other)))
        g.git(target,'update-ref','HEAD',commit)
        g.git(target,'update-ref',tag,git.V5_TREE)
        reject(lambda:compiler.verify_local_tag(g,target,tag,commit))
        g.git(target,'update-ref',tag,REPO,git.V5_TREE)
        try:
            compiler.verify_local_tag(g,target,tag,commit)
        except ValueError as e:
            assert 'conflicting local tag' in str(e)
        else:
            raise AssertionError('tag pointing to another commit accepted')
        g.git(target,'update-ref',tag,commit,REPO)
        assert compiler.verify_local_tag(g,target,tag,commit)
    print('TAG_AND_MANIFEST_MISMATCH_REJECTION_PASS')
    # Same verified Repo invocation before and after adding exact base revisions.
    try:
        git.sync_local(g,root,launcher,(name,))
    except subprocess.CalledProcessError as e:
        assert e.returncode==1
    else:
        raise AssertionError('expected missing tag failure')
    try:
        with compiler.temporary_revisions(root,extra):
            assert git.manifest_map(repo('manifest'))==expected
            raise InterruptedError()
    except InterruptedError:
        assert repo('manifest')==before
    print('INTERRUPTED_EXTENSION_ROLLBACK_PASS')
    with compiler.temporary_revisions(root,extra):
        assert git.manifest_map(repo('manifest'))==expected
        git.sync_local(g,root,launcher,(name,))
        git.check_git_root(g,project,root,git.V5_REV,git.V5_TREE)
        git.verify_clean_worktrees(g,root,{name:git.V5_REV})
    assert repo('manifest')==before
    assert not compiler.verify_local_tag(g,project,tag,commit)
    print('VERIFIED_MANIFEST_PINS',len(expected),'TAG_EXPRESSIONS',len(tags))
    print('REAL_BUILD_TOOLS_ONLY_LOCAL_SYNC_AND_ROLLBACK_PASS')


if __name__=='__main__':
    root,kernel=(Path(p).resolve(strict=True) for p in sys.argv[1:])
    files,_,_=compiler_bundle(Path(__file__).parent)
    with tempfile.TemporaryDirectory() as tmp:
        for name,data in files.items():
            (Path(tmp)/name).write_bytes(data)
        # Use a new interpreter so every imported guest module is the sealed copy.
        subprocess.run([sys.executable,'-I','-B','-S','-c',
            'import sys; sys.path[:0]=sys.argv[1:3]; from verify_v5_tag_sync import test,Path; '
            'test(Path(sys.argv[3]),Path(sys.argv[4]))',tmp,str(Path(__file__).resolve().parent),
            str(root),str(kernel)],env={'HOME':tmp,'PATH':os.environ['PATH'],'LANG':'C.UTF-8'},
            check=True,timeout=135)
