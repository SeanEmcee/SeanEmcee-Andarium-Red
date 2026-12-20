"""Render the reviewed January build into a fresh external directory. Never push or launch."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

import andarium_v5_renewal as plan
from datetime import datetime, timezone

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parent


def git(*args, data=None):
    return subprocess.check_output(['git', *args], input=data, cwd=REPO, timeout=30).decode().strip()


def once(data, old, replacement):
    plan.require(data.count(old) == 1, 'unexpected template')
    return data.replace(old, replacement)


def render(evidence, now, parent, dest):
    plan.review(evidence, now)
    plan.require(re.fullmatch('[0-9a-f]{40}', parent) and parent==git('rev-parse','HEAD'),
                 'head changed')
    plan.require(not git('status','--porcelain') and
                 git('rev-parse','HEAD:host')=='9ea3fc022434a042d1308edd56d0e4aaa5de2d90',
                 'checkout changed')
    plan.require(not dest.resolve().is_relative_to(REPO) and not dest.exists(), 'fresh external directory')
    plan.compiler_bundle(TOOLS)
    export = once((TOOLS/'modal_v5_export.py').read_text(), "PREFIX = 'andarium-v5-1001-c35d4a0'",
                  "PREFIX = 'andarium-v5-1001-"+parent[:7]+"'")
    code = once((TOOLS/'andarium_v5_renewal.py').read_text(), "PARENT = ''", "PARENT = "+repr(parent))
    code = once(code, "EXPORT = ''", "EXPORT = "+repr(hashlib.sha256(export.encode()).hexdigest()))
    code = once(code, "EVIDENCE = None", "EVIDENCE = "+repr(evidence))
    compile(code,'andarium_v5_renewal.py','exec')
    compile(export,'modal_v5_export.py','exec')
    workflow = (TOOLS/'andarium_v5_renewal.yml.in').read_text()
    plan.require(workflow.count('@@P@@')==2, 'parent marker')
    workflow = workflow.replace('@@P@@',parent)
    for key, body in [('CONTROLLER',code),('EXPORT',export)]:
        workflow=once(workflow,'@@'+key+'@@',git('hash-object','--stdin',data=body.encode()))
    plan.require('@@' not in workflow, 'unbound workflow')
    dest.mkdir(mode=0o700)
    for filename,text in [('andarium_v5_renewal.py',code),('modal_v5_export.py',export),
                          ('andarium-v5-android-renewal.yml',workflow)]:
        with (dest/filename).open('xb') as f:
            f.write(text.encode())


if __name__ == '__main__':
    source, parent, target = sys.argv[1:]
    render(json.loads(Path(source).read_bytes()), datetime.now(timezone.utc), parent, Path(target))
