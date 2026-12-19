"""Regression for concurrency and fail-stop semantics only. No guest launch."""
from collections import Counter
from pathlib import Path
from threading import Barrier, Event, Lock
import sys
from andarium_v5_stage import compiler_bundle
from modal_existing_input_evidence import pins
from modal_offline_repo import Guard
from modal_v5_compile import check_worktrees


def test(manifest):
    projects = pins(manifest.read_bytes())
    paths = list(projects)
    files, _, _ = compiler_bundle(Path(__file__).parent)
    data = files['modal_offline_repo.py']
    assert data.count(b'check_worktrees(guard,expected,inspect)')==1
    assert data.count(b"guard.git(aosp/path,'status','--porcelain','--untracked-files=normal')")==1
    lock = Lock()
    first = Barrier(16,timeout=5)
    seen = Counter()
    advanced = Event()
    started = set()
    peak = 0

    def inspect(path):
        nonlocal peak
        with lock:
            seen[path] += 1
            started.add(path)
            peak = max(len(started),peak)
        try:
            if path in paths[:16]:
                first.wait()
            if path==paths[0]:
                assert advanced.wait(5)
            if path==paths[32]:
                advanced.set()
            return path
        finally:
            with lock:
                started.remove(path)

    check_worktrees(Guard(12,1),projects,inspect)
    assert not started and peak==16 and seen==Counter(paths)
    print('ALL_PROJECT_ORDINALS_ONCE',len(projects),'PEAK',peak,'ADVANCED_PAST_32')

    def reject(error, guard, operation):
        try:
            check_worktrees(guard,projects,operation)
        except error:
            assert not started
        else:
            raise AssertionError('failure not propagated')

    def dirty(path):
        with lock:
            started.add(path)
        try:
            if path==paths[16]:
                raise RuntimeError('reader failed')
            return path
        finally:
            with lock:
                started.remove(path)

    reject(RuntimeError,Guard(5,1),dirty)
    reject(ValueError,Guard(5,1),lambda p: 'different')
    expired = Guard(1,1)
    expired.deadline = 0
    reject(TimeoutError,expired,lambda _:sys.exit(1))
    print('READ_FAILURE_DRAIN_IDENTITY_AND_EXPIRY_PASS')


if __name__=='__main__':
    test(Path(sys.argv[1])/'android/lineage-24/metadata/base-manifest.xml')
