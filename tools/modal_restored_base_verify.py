"""Read-only restored-base verifier for a future isolated builder.

No provisioning, fetch, patching, marker creation, or compile admission.
Run only on an already-authorized x86_64 builder with outbound network
blocked; environment flags are additional protection, not a network sandbox.
"""
import argparse
import os
from pathlib import Path
import subprocess
import sys

from modal_existing_input_evidence import pins, CAP
from modal_checkpoint_transport import PINS


def git(path, *args, timeout=120):
    env = os.environ.copy()
    for key in tuple(env):
        if key.startswith('GIT_'):
            del env[key]
    env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL='/dev/null',
               GIT_TERMINAL_PROMPT='0', GIT_NO_LAZY_FETCH='1',
               GIT_OPTIONAL_LOCKS='0', GIT_ALLOW_PROTOCOL='')
    return subprocess.check_output(
        ['git', '-C', str(path), *args], text=True, timeout=timeout, env=env
    ).strip()


def verify_projects(root, expected, *, workers=4, timeout=None, progress=None):
    """Same root/HEAD/object invariants, two Git calls per project.

    Bounded batches avoid scheduling the entire manifest on failure. The
    optional phase deadline includes both Git calls and path resolution.
    """
    from concurrent.futures import ThreadPoolExecutor
    from time import monotonic
    if type(workers) is not int or not 1 <= workers <= 4:
        raise ValueError('invalid verification concurrency')
    if timeout is not None and (type(timeout) not in (int, float) or not 0 < timeout <= 1800):
        raise ValueError('invalid verification deadline')
    start = monotonic()
    deadline = None if timeout is None else start + timeout
    root = root.resolve(strict=True)
    items = list(expected.items())
    def remaining():
        if deadline is None:
            return 120
        left = deadline - monotonic()
        if left <= 0:
            raise TimeoutError('base verification phase deadline reached')
        return min(120, left)
    def one(item):
        name, revision = item
        remaining()
        path = root / name
        if not path.is_dir() or path.resolve(strict=True) != path:
            raise ValueError('missing or redirected project: ' + name)
        # One Git process provides the same four independently checked values.
        lines = git(path, 'rev-parse', '--path-format=absolute', '--show-toplevel',
                    '--absolute-git-dir', '--git-common-dir', 'HEAD',
                    timeout=remaining()).splitlines()
        if len(lines) != 4:
            raise ValueError('unexpected Git identity response: ' + name)
        top, gitdir, common = (Path(p).resolve(strict=True) for p in lines[:3])
        if top != path:
            raise ValueError('project resolved to enclosing repository: ' + name)
        if not gitdir.is_relative_to(root) or not common.is_relative_to(root):
            raise ValueError('Git metadata outside restored tree: ' + name)
        if lines[3] != revision:
            raise ValueError('wrong base revision: ' + name)
        if git(path, 'cat-file', '-t', revision, timeout=remaining()) != 'commit':
            raise ValueError('missing commit object: ' + name)
        remaining()
    count = 0
    if progress is not None:
        progress(0, len(items), 0.0)
    with ThreadPoolExecutor(max_workers=workers) as executor:
        for offset in range(0, len(items), workers * 4):
            for _ in executor.map(one, items[offset:offset+workers*4]):
                count += 1
                if progress is not None and (count % 50 == 0 or count == len(items)):
                    progress(count, len(items), round(monotonic()-start, 3))
            remaining()
    return count

def verify_base(aosp, kernarium):
    aosp = aosp.resolve(strict=True)
    kernarium = kernarium.resolve(strict=True)
    if git(kernarium, 'rev-parse', 'HEAD') != PINS['kernarium']:
        raise ValueError('wrong Kernarium revision')
    manifest = kernarium / 'android/lineage-24/metadata/base-manifest.xml'
    with manifest.open('rb') as f:
        raw = f.read(CAP+1)
    if len(raw) > CAP:
        raise ValueError('manifest too large')
    expected = pins(raw)
    count = verify_projects(aosp, expected)
    if count != 1239:
        raise ValueError('base project count differs')
    print('RESTORED_BASE_WORKING_TREE_HEADS_VERIFIED=1239', flush=True)
    # Preserve original verifier, including auxiliary source integrity and
    # Repo cleanliness checks. No source-prepared marker is created here.
    subprocess.run(['sh', str(kernarium / 'android/lineage-24/build/preflight.sh'),
                    '--aosp-source', str(aosp), '--source-only'],
                   check=True, timeout=1800)
    print('ORIGINAL_SOURCE_ONLY_PREFLIGHT_PASS; PATCH_AND_LFS_ADMISSION_SEPARATE')


def selftest():
    import tempfile
    def run(*args, cwd):
        subprocess.run(args, cwd=cwd, check=True, stdout=subprocess.DEVNULL)
    def reject(fn):
        try:
            fn()
        except (ValueError, OSError, subprocess.CalledProcessError):
            return
        raise AssertionError('invalid project accepted')
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        p = root / 'external' / 'fixture'; p.mkdir(parents=True)
        run('git','init','-q',cwd=p)
        run('git','-c','user.name=Fixture','-c','user.email=fixture@localhost','commit','--allow-empty','-qm','fixture',cwd=p)
        sha = git(p,'rev-parse','HEAD')
        assert verify_projects(root, {'external/fixture':sha}) == 1
        reject(lambda:verify_projects(root, {'external/fixture':'0'*40}))
        reject(lambda:verify_projects(root, {'external/missing':sha}))
        (p/'child').mkdir()
        reject(lambda:verify_projects(root, {'external/fixture/child':sha}))
        (root/'alias').symlink_to(p, target_is_directory=True)
        reject(lambda:verify_projects(root, {'alias':sha}))
        elsewhere = root.parent / (root.name+'-outside')
        try:
            run('git','init','-q','--separate-git-dir',str(elsewhere),str(root/'redirected'),cwd=root)
            reject(lambda:verify_projects(root, {'redirected':sha}))
        finally:
            import shutil
            shutil.rmtree(elsewhere)
    print('PASS: actual Git fixture, wrong/missing/nested/redirected checkout rejection; not full restored-source verification')


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--selftest', action='store_true')
    p.add_argument('--aosp', type=Path)
    p.add_argument('--kernarium', type=Path)
    a = p.parse_args()
    if a.selftest and not a.aosp and not a.kernarium:
        selftest()
    elif not a.selftest and a.aosp and a.kernarium and a.aosp.is_absolute() and a.kernarium.is_absolute():
        verify_base(a.aosp, a.kernarium)
    else:
        p.error('choose selftest or explicit existing absolute source paths')
