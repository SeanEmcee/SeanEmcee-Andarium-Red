"""Credential-free push routing; never allocate or read provider resources."""
import json
import os
from pathlib import Path
import re
import subprocess

from modal_qualification_admission import check_event

CONSUMED='473127d5b2e5629d7168a9d96a1cf672ecd92e95'
OLD_APPROVAL='docs/modal-writable-retry-authorization.json'
APPROVAL='docs/modal-writable-corrected-authorization.json'
BRANCH='refs/heads/build/modal-android17-readiness'
SHA=re.compile(r'[0-9a-f]{40}')

def git(root,*args):
    return subprocess.check_output(['git','-C',str(root),*args],timeout=15)

def push_delta(root,env):
    check_event(env)
    sha=env.get('GITHUB_SHA','')
    if not SHA.fullmatch(sha):
        raise ValueError('missing exact push SHA')
    event_path=Path(env['GITHUB_EVENT_PATH'])
    if not 0<event_path.stat().st_size<=8*1024**2:
        raise ValueError('push event outside bound')
    event=json.loads(event_path.read_bytes())
    parent=event.get('before')
    if not isinstance(parent,str) or not SHA.fullmatch(parent) or parent=='0'*40:
        raise ValueError('missing single push parent')
    if (event.get('after'),event.get('ref'),event.get('forced'),event.get('deleted'),event.get('created'))!=(sha,BRANCH,False,False,False):
        raise ValueError('not an ordinary nonforce branch push')
    if git(root,'rev-parse','HEAD').decode().strip()!=sha:
        raise ValueError('checkout does not match push')
    if git(root,'rev-list','--parents','-n','1',sha).decode().split()!=[sha,parent]:
        raise ValueError('push is not one direct commit')
    if git(root,'diff','--name-only','HEAD','--'):
        raise ValueError('tracked checkout drift')
    changes=tuple(git(root,'diff-tree','--no-commit-id','--name-status','--no-renames','-r',sha).decode().splitlines())
    return sha,parent,changes

def route(root,env):
    root=Path(root).resolve(strict=True)
    sha,parent,changes=push_delta(root,env)
    # The historical authorization can never be used even if a caller
    # somehow presents the old checkout or replays its first push.
    if sha==CONSUMED:
        raise ValueError('consumed authorization commit')
    if git(root,'diff','--name-only',CONSUMED,sha,'--',OLD_APPROVAL) or git(root,'diff','--name-only','HEAD','--',OLD_APPROVAL):
        raise ValueError('consumed authorization changed')
    if any(line.split('\t')[-1]==OLD_APPROVAL for line in changes):
        raise ValueError('consumed authorization touched')
    p=root/APPROVAL
    if p.exists() or p.is_symlink():
        if changes!=('A\t'+APPROVAL,) or not p.is_file() or p.is_symlink() or p.resolve(strict=True)!=p or not 0<p.stat().st_size<=4096:
            raise ValueError('new authorization must be sole added file in exact push')
        if p.read_bytes()!=git(root,'show',sha+':'+APPROVAL):
            raise ValueError('new authorization bytes differ')
        return 'qualification'
    if any(line.split('\t')[-1]==APPROVAL for line in changes):
        raise ValueError('new authorization removed or missing')
    return 'review'

def main():
    result=route(Path(__file__).resolve().parent.parent,os.environ)
    print('WRITABLE_PUSH_ROUTE='+result,flush=True)
    with open(os.environ['GITHUB_OUTPUT'],'a',encoding='utf-8') as out:
        out.write('route='+result+'\n')

if __name__=='__main__':main()
