"""New path-map regression only; no repeated compression or provider tests."""
import subprocess
import tempfile
from pathlib import Path
from time import monotonic
from modal_upstream_largest_paths import largest_paths
from test_modal_retained_git_donor import reject,oid

def git(root,*args):
    return subprocess.check_output(['git','-C',str(root),*args],timeout=10).strip().decode()
def run():
    with tempfile.TemporaryDirectory() as td:
        root=Path(td).resolve();git(root,'init','--object-format=sha1','-q')
        big=b'large-object\n';small=b'small\n'
        (root/'large').write_bytes(big);(root/'alias').write_bytes(big)
        (root/'small').write_bytes(small);(root/'link').symlink_to('large')
        git(root,'add','.');git(root,'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','fixture')
        rev=git(root,'rev-parse','HEAD');expected={oid(big):len(big),oid(small):len(small),oid(b'large'):5}
        proof,rows=largest_paths(root,rev,oid(big),expected,deadline=monotonic()+10,count=3)
        assert rows[0]['oid']==oid(big) and rows[0]['regular_aliases']==2
        assert rows[0]['paths']==[{'path':'alias','mode':'100644'},{'path':'large','mode':'100644'}]
        assert next(x for x in rows if x['oid']==oid(b'large'))['regular_aliases']==0
        reject(lambda:largest_paths(root,rev,oid(big),expected|{'0'*40:1},deadline=monotonic()+10,count=3))
        reject(lambda:largest_paths(root,rev,oid(big),expected,deadline=monotonic()-1,count=3),TimeoutError)
    print('LARGEST_PATH_ALIAS_AND_TYPE_REGRESSION_PASS; NO_PROVIDER_ACCESS',flush=True)
if __name__=='__main__':run()
