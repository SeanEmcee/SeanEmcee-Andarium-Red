"""Local regression of the sealed V5 verifier. No provider access or build."""
from contextlib import redirect_stdout
import hashlib
from io import StringIO
from pathlib import Path
import subprocess
import sys
import tempfile
from time import monotonic
from unittest.mock import patch



def exercise(root):
    guest = root / 'guest'
    sys.path.insert(0, str(guest))
    import modal_v5_compile as compiler
    import modal_restored_base_verify as reader

    assert Path(reader.__file__).parent == Path(compiler.__file__).parent == guest
    reader.selftest()
    repo = root / 'base' / 'project'
    repo.mkdir(parents=True)
    reader.git(repo, 'init', '-q')
    reader.git(repo, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
               'commit', '--allow-empty', '-qm', 'fixture')
    sha = reader.git(repo, 'rev-parse', 'HEAD')
    expected = {repo.name: sha}

    def check(seconds=600):
        return reader.verify_projects(repo.parent, expected, timeout=seconds)
    with patch.object(reader, 'git', wraps=reader.git) as git:
        assert check() == 1 and git.call_count == 2
        assert git.call_args.kwargs['timeout'] == 120
    with patch.object(compiler, 'LOWER', repo.parent):
        for seconds, cap in [(600, 300), (165, 165), (5, 5)]:
            with patch.object(reader, 'git', wraps=reader.git) as git:
                assert check(seconds) == 1 and git.call_count == 2
                assert git.call_args.args == (repo, 'cat-file', '-t', sha)
                assert cap - 3 < git.call_args.kwargs['timeout'] <= cap
        real = reader.git
        for label, error in [('TIMEOUT', subprocess.TimeoutExpired('private', 120)),
                             ('EXIT', subprocess.CalledProcessError(128, 'private')),
                             ('OSERROR', OSError('private'))]:
            def fail(path, op, *args, **kwargs):
                if op == 'cat-file':
                    raise error
                return real(path, op, *args, **kwargs)
            output = StringIO()
            with patch.object(reader, 'git', side_effect=fail) as git, redirect_stdout(output):
                try:
                    check()
                except type(error) as exc:
                    assert exc is error
                else:
                    raise AssertionError('failed commit read accepted')
                assert git.call_count == 2
            digest = hashlib.sha256(repo.name.encode()).hexdigest()
            assert output.getvalue() == f'V5_COMMIT_READ {label} {digest}\n'
        with patch.object(reader, 'git') as git:
            try:
                compiler.pinned_commit_type(git, repo, repo.name, sha, monotonic()-1)
            except TimeoutError:
                git.assert_not_called()
            else:
                raise AssertionError('expired deadline accepted')
    print('V5_COMMIT_READ_REAL_GIT_LIMITS_FAILURES_REDACTION_NO_RETRY_PASS')


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('verification requires assertions')
    if len(sys.argv) == 1:
        from andarium_v5_stage import compiler_bundle
        files, _, _ = compiler_bundle(Path(__file__).parent)
        with tempfile.TemporaryDirectory() as temp:
            guest = Path(temp).resolve() / 'guest'
            guest.mkdir()
            for name, data in files.items():
                (guest / name).write_bytes(data)
            subprocess.run([sys.executable, '-I', '-S', '-B', __file__, temp],
                           timeout=60, check=True)
    else:
        exercise(Path(sys.argv[1]).resolve(strict=True))
