"""Measure actual read-only LFS discovery without changing the owning source.

Only disposable independent Git repositories, the same original manifest
project count, and real Git LFS pointers. No provider, authorization,
network, shared mutable counters, or production readiness claim.
"""
from pathlib import Path
from time import monotonic
import hashlib
import shutil
import tempfile
from modal_offline_repo import Guard,lfs_entries,_project_batches
from test_modal_runtime_scale_diagnostic import COUNT,LFS_COUNT,PAYLOAD_SIZE,template,git,timed

def main():
    with tempfile.TemporaryDirectory(prefix='andarium-lfs-discovery-') as td:
        tmp=Path(td).resolve()
        plain=tmp/'plain';lfs=tmp/'lfs'
        revisions={False:template(plain,False),True:template(lfs,True)}
        root=tmp/'aosp';root.mkdir()
        metadata=root/'.repo/projects';metadata.mkdir(parents=True)
        projects=[]
        for n in range(COUNT):
            name='project-%04d'%n
            is_lfs=n<LFS_COUNT
            src=lfs if is_lfs else plain
            tree=root/name;gd=metadata/(name+'.git')
            shutil.copytree(src/'.git',gd)
            shutil.copytree(src,tree,ignore=shutil.ignore_patterns('.git'))
            (tree/'.git').write_text('gitdir: '+str(gd)+'\n')
            projects.append(tree)
        expected_oid=hashlib.sha256((lfs/'payload.bin').read_bytes()).hexdigest()
        def serial():
            g=Guard(180,16*1024**2)
            out=[lfs_entries(g,p) for p in projects]
            assert g.bytes==LFS_COUNT*PAYLOAD_SIZE and g.files==0
            return out
        def parallel():
            from contextlib import closing
            shared=Guard(180,16*1024**2)
            def inspect(p):
                # No shared accounting mutation; all commands use the same
                # original absolute deadline, identical isolated environment.
                local=Guard(180,shared.limit)
                local.deadline=shared.deadline
                rows=lfs_entries(local,p)
                assert local.bytes==sum(size for _,_,size in rows) and local.files==0
                return rows,local.bytes
            result=[]
            with closing(_project_batches(shared,projects,inspect)) as batches:
                for batch in batches:
                    for rows,count in batch:
                        shared.remaining()
                        if shared.bytes+count>shared.limit:
                            raise ValueError('LFS payload reservation exceeded')
                        shared.bytes+=count
                        result.append(rows)
            assert shared.bytes==LFS_COUNT*PAYLOAD_SIZE and shared.files==0
            return result
        before,s=timed('LFS_DISCOVERY_SERIAL',serial)
        after,p=timed('LFS_DISCOVERY_FOUR_READERS',parallel)
        assert before==after==[[('payload.bin',expected_oid,PAYLOAD_SIZE)] if n<LFS_COUNT else [] for n in range(COUNT)]
        for project in projects[:LFS_COUNT]:
            assert hashlib.sha256((project/'payload.bin').read_bytes()).hexdigest()==expected_oid
            assert git(project,'rev-parse','HEAD').decode().strip()==revisions[True]
        print('LFS_DISCOVERY_EQUIVALENT projects=%d pointers=%d bytes=%d serial_over_parallel=%.4f'%(COUNT,LFS_COUNT,LFS_COUNT*PAYLOAD_SIZE,s/p),flush=True)
        print('LFS_DISCOVERY_LOCAL_DIAGNOSTIC_PASS; NO_PROVIDER_ACCESS; NOT_ANDROID_PREPARATION',flush=True)

if __name__=='__main__':main()
