"""Actual Actions push + exact Git history + isolated local authorization cases."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

from modal_writable_push_route import (APPROVAL, OLD_APPROVAL, CONSUMED, BRANCH,
                                       git, push_delta, route)

def reject(fn,why):
    try:fn()
    except ValueError as e:
        print('EXPECTED_ROUTING_REJECTION '+why+': '+str(e),flush=True)
        return
    raise AssertionError('unsafe routing accepted: '+why)

def main():
    root=Path(__file__).resolve().parent.parent
    actual=os.environ.copy()
    assert route(root,actual)=='review'
    raw=json.loads(Path(actual['GITHUB_EVENT_PATH']).read_bytes())
    print('ACTUAL_PUSH_REVIEW_ROUTE_PASS; HEAD_COMMIT_ADDED_PRESENT='+str('added' in (raw.get('head_commit') or {})),flush=True)
    assert git(root,'diff-tree','--no-commit-id','--name-status','--no-renames','-r',CONSUMED).decode().splitlines()==['A\t'+OLD_APPROVAL]
    # Test the actual historical authorization commit, never push it.
    with tempfile.TemporaryDirectory(prefix='andarium-route-fixture-') as td:
        temp=Path(td)
        repo=temp/'repo'
        subprocess.run(['git','clone','--quiet','--shared','--no-checkout',str(root),str(repo)],check=True,timeout=15)
        git(repo,'config','user.email','fixture@example.invalid')
        git(repo,'config','user.name','Local fixture')
        event=temp/'event.json'
        def env_for(sha,parent,**updates):
            event.write_text(json.dumps({'before':parent,'after':sha,'ref':BRANCH,'forced':False,
                 'deleted':False,'created':False,'head_commit':{'id':sha}}|updates))
            return actual|{'GITHUB_SHA':sha,'GITHUB_EVENT_PATH':str(event)}
        def checkout(sha):
            git(repo,'checkout','--quiet','--detach',sha)
        def head():return git(repo,'rev-parse','HEAD').decode().strip()
        def commit(*paths):
            git(repo,'add','--',*paths)
            git(repo,'commit','--quiet','-m','Local routing fixture; no push')
            return head()
        checkout(CONSUMED)
        parent=git(repo,'rev-parse','HEAD^').decode().strip()
        oldenv=env_for(CONSUMED,parent)
        assert push_delta(repo,oldenv)[2]==('A\t'+OLD_APPROVAL,)
        reject(lambda:route(repo,oldenv),'actual historical authorization-only commit consumed')
        current=actual['GITHUB_SHA']
        checkout(current)
        p=repo/APPROVAL
        p.write_text('{"fixture":true}\n')
        first=commit(APPROVAL)
        env=env_for(first,current)
        assert route(repo,env)=='qualification'
        print('SOLE_NEW_AUTHORIZATION_ADDITION_ROUTE_PASS; LOCAL_GIT_ONLY',flush=True)
        reject(lambda:route(repo,env|{'GITHUB_RUN_ATTEMPT':'2'}),'rerun')
        reject(lambda:route(repo,env_for(first,current,forced=True)),'forced push')
        reject(lambda:route(repo,env_for(first,parent)),'multi-commit push')
        p.write_text('{"fixture":false}\n')
        reject(lambda:route(repo,env_for(first,current)),'working tree drift')
        git(repo,'checkout','--',APPROVAL)
        (repo/'route-fixture.txt').write_text('second commit')
        later=commit('route-fixture.txt')
        reject(lambda:route(repo,env_for(later,first)),'authorization carried forward')
        checkout(current)
        p.write_text('{"fixture":true}\n')
        (repo/'route-fixture.txt').write_text('unrelated')
        mixed=commit(APPROVAL,'route-fixture.txt')
        reject(lambda:route(repo,env_for(mixed,current)),'mixed source and authorization')
        checkout(current)
        old=repo/OLD_APPROVAL
        old.write_text('{}\n')
        modified=commit(OLD_APPROVAL)
        reject(lambda:route(repo,env_for(modified,current)),'consumed approval modified')
        checkout(current)
        p.write_text('{"fixture":true}\n')
        reject(lambda:route(repo,env_for(current,git(repo,'rev-parse','HEAD^').decode().strip())),'untracked approval')
    print('PUSH_ROUTING_REGRESSION_PASS; NO_PROVIDER_ACCESS',flush=True)

if __name__=='__main__':main()
