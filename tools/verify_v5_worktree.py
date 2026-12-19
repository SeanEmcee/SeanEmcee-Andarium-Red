"""Regression for the genuine, locally retained build-tools pack. No network or VM."""
from contextlib import contextmanager
from pathlib import Path
import sys
import tempfile

import andarium_v5_candidate as candidate
import modal_offline_repo as repo
from modal_v5_compile import require, stage_worktree


def verify(archive):
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d).resolve()
        candidate.unpack(archive, tmp/'verified')
        objects = tmp/'verified/objects'
        guard = repo.Guard(240,1)
        root, tree, store = candidate.prepare_project(guard,tmp,objects)
        original = (tree/'.git').read_bytes()
        expected = {repo.V5_PATH:repo.V5_REV}
        index = root/'.repo/projects'/(repo.V5_PATH+'.git')/'index'
        # Test the checkout itself, independent of the live mount guard.
        attach = contextmanager(repo._attach_verified_pack)
        with attach(guard,root,objects):
            status = guard.git(tree,'status','--porcelain','-z').split(b'\0')[:-1]
            require(len(status)==7201 and all(s.startswith(b'D  ') for s in status), 'unexpected baseline')
            try:
                repo.verify_clean_worktrees(guard,root,expected)
                raise AssertionError('missing checkout admitted')
            except ValueError as exc:
                require(str(exc)=='dirty source project: '+repo.V5_PATH, 'unexpected rejection')
            print('INDEXLESS_PINNED_CHECKOUT_REJECTED',len(status),flush=True)
            work = tmp/'complete'
            require(stage_worktree(guard,root,work) and index.is_file(),'no repair')
            require({p.name for p in tree.iterdir()}=={'.git'}, 'original checkout changed')
            # Use the same logical path in this temporary tree. The provider
            # binds into private namespaces and must be verified separately.
            tree.rename(tmp/'saved')
            work.rename(tree)
            try:
                repo.check_git_root(guard,tree,root,repo.V5_REV,repo.V5_TREE)
                repo.verify_clean_worktrees(guard,root,expected)
                require(not stage_worktree(guard,root,tmp/'unused'), 'clean input replaced')
                require(not (tmp/'unused').exists(), 'unexpected scratch')
            finally:
                tree.rename(work)
                (tmp/'saved').rename(tree)
            known = tree/'Android.bp'
            known.write_bytes((work/'Android.bp').read_bytes()+b'\n')
            retained = known.read_bytes(),index.read_bytes()
            try:
                stage_worktree(guard,root,tmp/'refused')
                raise AssertionError('modified worktree admitted')
            except ValueError as exc:
                require(str(exc)=='existing or generated payload differs','unexpected rejection')
            require(retained==(known.read_bytes(), index.read_bytes()),'payload or index overwritten')
            require((tree/'.git').read_bytes()==original, 'metadata redirected')
        require(not (store/'info/alternates').exists(),'alternate leaked')
        print('PINNED_CHECKOUT_RESTORED_CLEAN_GATE_PASS MODIFICATION_REJECTED ORIGINAL_PRESERVED')


if __name__ == '__main__':
    verify(Path(sys.argv[1]).resolve(strict=True))
