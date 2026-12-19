"""Conditional execution entry for Andarium V5. Never reuse an old provider claim."""
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
BRANCH = 'refs/heads/build/andarium-v5-guest-20261218'
REPO = 'SeanEmcee/SeanEmcee-Andarium-Red'
SOURCE = {
    'launcher_src': '49e9ba6c79e28f61ddec1dc16d5f420eae32ac5c',
    'guest_clipboard': '96214bad94f7abd45bf84f7b62da80ffa098786f',
    'install_source_overlay.py': 'de5a6c1383e96f00a2faab9b356ac484dce6274d',
    'scripts/preflight_android_guest_java.sh': 'd7c8e108f67a17d4e1b19563904db142f85103a4',
}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT, text=True, timeout=10).strip()


def public_guest(event, env, head):
    repo = event['repository']
    require(repo['id'] == 1464535596 and repo['full_name'] == REPO
            and repo['visibility'] == 'public' and repo['private'] is False, 'public repository required')
    require(event['forced'] is False and event['deleted'] is False
            and event['ref'] == env['GITHUB_REF'] == BRANCH
            and event['after'] == env['GITHUB_SHA'] == head, 'push identity mismatch')
    required = {'GITHUB_EVENT_NAME': 'push', 'GITHUB_REPOSITORY': REPO,
                'GITHUB_REPOSITORY_ID': '1464535596', 'GITHUB_ACTIONS': 'true',
                'GITHUB_JOB': 'guest', 'ATTEMPT': '1', 'GITHUB_RUN_ATTEMPT': '1',
                'HOST_TYPE': 'github-hosted', 'RUNNER_OS': 'Linux',
                'RUNNER_ARCH': 'X64', 'ImageOS': 'ubuntu24',
                'GITHUB_WORKFLOW_REF': REPO + '/.github/workflows/andarium-v5-guest.yml@' + BRANCH}
    require(all(env.get(k) == v for k, v in required.items()), 'runner, workflow or attempt mismatch')
    require(not any(k.startswith('MODAL_') or k in ('GH_TOKEN', 'GITHUB_TOKEN') for k in env),
            'component job must run without provider credentials')


def run(phase):
    # A successful standard runner check never grants a provider or production capability.
    require(phase == 'guest', 'no independent financial and capacity admission for this phase')
    head = git('rev-parse', 'HEAD')
    public_guest(json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_bytes()), os.environ, head)
    require(not git('status', '--porcelain', '--untracked-files=all'), 'checkout changed')
    for path, oid in SOURCE.items():
        require(git('rev-parse', 'HEAD:' + path) == oid, 'unreviewed guest source ' + path)
    print('ADMITTED public standard runner, guest components only', head, flush=True)
    child_env = {k: os.environ[k] for k in ('PATH', 'HOME', 'ANDROID_HOME', 'RUNNER_TEMP')}
    if os.environ.get('RETAIN_VERIFIED_GUEST') == '1':
        child_env['RETAIN_VERIFIED_GUEST'] = '1'
    subprocess.run([sys.executable, '-I', '-B', 'scripts/build_guest_components.py'],
                   cwd=ROOT, env=child_env, check=True, timeout=300)


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('one explicit phase required')
    run(sys.argv[1])
