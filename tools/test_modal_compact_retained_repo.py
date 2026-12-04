"""Actual upstream pinned control fixture, no Modal access."""
from pathlib import Path
import sys
from unittest.mock import patch
from modal_offline_repo import Guard, check_git_root
import modal_offline_producer as p
import modal_prepare_guest as g

def rejects(fn, prefix):
    try:
        fn()
    except ValueError as exc:
        assert str(exc).startswith(prefix),str(exc)
    else:
        raise AssertionError('invalid retained control admitted')

def main(root):
    guard=Guard(35,1)
    control=root/'.repo'
    code=control/'repo'
    expected='d7c431b9968d928373fe9b463a51d304d3b2c48a'
    tree='ef07fad6abcb54fef7e459f24031d8ce7bc64081'
    assert (p.REPO,p.REPO_TREE)==(expected,tree)
    rejects(lambda:check_git_root(guard,code,control,
        '83eb32ef8758d5f89bdc7237b7513e40cadd1409',
        '466b0476f47aa62e4f64e385214cc55e315aa028'),'Git revision mismatch:')
    assert p.check_repo_control(guard,root)==code/'repo'
    assert g.check_repo_control is p.check_repo_control
    with patch.object(p,'REPO_TREE','0'*40):
        rejects(lambda:p.check_repo_control(guard,root),'Git tree mismatch:')
    wrapper=control/'manifest.xml'
    raw=wrapper.read_bytes()
    try:
        wrapper.write_text('<manifest><include name="unreviewed.xml" /></manifest>')
        rejects(lambda:p.check_repo_control(guard,root),'manifest wrapper')
    finally:
        wrapper.write_bytes(raw)
    assert p.check_repo_control(guard,root)==code/'repo'
    print('RETAINED_REPO_EXACT_PRODUCTION_PIN_AND_REJECTION_PASS; NO_PROVIDER_ACCESS',flush=True)

if __name__=='__main__':main(Path(sys.argv[1]).resolve(strict=True))
