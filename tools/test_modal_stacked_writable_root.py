"""Actual Linux stacked writable provider-root regression, no Modal access."""
import ast
import os
from pathlib import Path
import subprocess
import tempfile
from time import monotonic
from unittest.mock import patch

import modal_compact_topology as t
from modal_changed_layer import mount_rows,descriptor_mount_id,mount_record,readonly_mount,hash_image
from modal_compact_guest import setup_views
from modal_compact_layer import publish_scoped,recover
from modal_checkpoint_transport import prefix
from modal_writable_runtime_probe import fixture_image,plan_for,SIZE,CAP

BASE='8a67c68ccfe239281ba0ec07dd3b03770398def4'
GEN='layer-compact-dedup-local-stacked-root-fixture'
PLAN=plan_for(146*t.GIB,0)

def reject(fn,why):
    try:fn()
    except ValueError as exc:
        print('EXPECTED_REJECTION '+why+': '+str(exc),flush=True)
        return
    raise AssertionError('unsafe mount admitted: '+why)

def cmd(*args):
    subprocess.run(args,check=True,timeout=12,stdout=subprocess.DEVNULL)

def old_identity():
    raw=subprocess.check_output(['git','show',BASE+':tools/modal_compact_topology.py'],text=True)
    fn=next(n for n in ast.parse(raw).body if isinstance(n,ast.FunctionDef) and n.name=='mount_identity')
    scope=dict(vars(t))
    exec(compile(ast.Module(body=[fn],type_ignores=[]),'original','exec'),scope)
    return scope['mount_identity']

class Reader:
    def __init__(self,root):self.root=root
    def read(self,key):
        if not key.startswith(prefix(GEN)):raise ValueError('fixture scope')
        with (self.root/key.removeprefix(prefix(GEN))).open('rb') as f:
            while block:=f.read(65536):yield block

def main():
    old=old_identity()
    with tempfile.TemporaryDirectory(prefix='andarium-writable-stack-',dir='/tmp') as td:
        root=Path(td).resolve()
        for n in ('hidden','visible','volume','views','scratch','local'):
            (root/n).mkdir()
        hidden,visible,volume,views,scratch,local=(root/n for n in ('hidden','visible','volume','views','scratch','local'))
        writer=root/'writer'
        live=();mounts=[]
        try:
            for src in (hidden,visible):
                cmd('mount','-t','tmpfs','-o','size=32m','tmpfs',str(src));mounts.append(src)
            (hidden/'receipt').write_bytes(b'hidden original')
            (visible/'receipt').write_bytes(b'visible retained')
            for n in ('a','b'):
                (visible/n).mkdir();(visible/n/'receipt').write_bytes(n.encode())
            cmd('mount','--bind',str(hidden),str(volume));mounts.append(volume)
            cmd('mount','-o','remount,bind,ro',str(volume))
            cmd('mount','--bind',str(visible),str(volume));mounts.append(volume)
            rows=mount_rows(volume)
            assert len(rows)==2
            fd=os.open(volume,os.O_PATH|os.O_DIRECTORY)
            try:mid=descriptor_mount_id(fd)
            finally:os.close(fd)
            # Same actual stacked topology, exact prior source function.
            reject(lambda:old(volume,readonly=False),'prior ambiguous writable mount')
            assert t.mount_identity(volume,readonly=False,provider_root=True)==mid
            assert not os.statvfs(volume).f_flag & os.ST_RDONLY
            assert (volume/'receipt').read_bytes()==b'visible retained'
            reject(lambda:t.mount_identity(volume,readonly=False),'strict local alias')
            reject(lambda:mount_record(volume),'strict cleanup unchanged')
            with patch.object(t,'mount_rows',return_value=tuple(reversed(rows))):
                assert t.mount_identity(volume,readonly=False,provider_root=True)==mid
            selected=next(row for row in rows if row[0]==mid)
            hidden_id=next(row[0] for row in rows if row[0]!=mid)
            with patch.object(t,'mount_rows',return_value=rows+(selected,)):
                reject(lambda:t.mount_identity(volume,readonly=False,provider_root=True),'duplicate effective ID')
            with patch.object(t,'mount_rows',return_value=tuple(row for row in rows if row[0]!=mid)):
                reject(lambda:t.mount_identity(volume,readonly=False,provider_root=True),'missing effective ID')
            with patch.object(t,'descriptor_mount_id',side_effect=[mid,hidden_id]):
                reject(lambda:t.mount_identity(volume,readonly=False,provider_root=True),'reopened descriptor differs')
            with patch.object(t,'mount_rows',side_effect=[rows,(selected,)]):
                reject(lambda:t.mount_identity(volume,readonly=False,provider_root=True),'mount table changed')
            for index in (1,4):
                conflict=list(selected);conflict[index]=b'rw,ro'
                bad=tuple(tuple(conflict) if row==selected else row for row in rows)
                with patch.object(t,'mount_rows',return_value=bad):
                    reject(lambda:t.mount_identity(volume,readonly=False,provider_root=True),'contradictory writable flags')
            cmd('mount','-o','remount,bind,ro',str(volume))
            assert readonly_mount(volume)[0]==mid
            reject(lambda:t.mount_identity(volume,readonly=False,provider_root=True),'effective read-only top')
            inputs=[(volume/'a',views/'a'),(volume/'b',views/'b')]
            end=monotonic()+90
            reject(lambda:setup_views(volume,writer,GEN,inputs,end),'read-only root rejected before generation')
            assert not (visible/prefix(GEN)).exists()
            cmd('mount','-o','remount,bind,rw',str(volume))
            # A nested mount must not be accepted at the outer root.
            cmd('mount','--bind',str(hidden),str(volume/'a'))
            try:reject(lambda:setup_views(volume,writer,GEN,inputs,end),'nested provider root')
            finally:cmd('umount',str(volume/'a'))
            assert not (visible/prefix(GEN)).exists()
            print('ACTUAL_STACKED_WRITABLE_ROOT_PRIOR_FAILURE_REPRODUCED; EFFECTIVE_KERNEL_ID_PASS',flush=True)
            print('WRITABLE_ROOT_AMBIGUITY_READONLY_DRIFT_AND_NESTED_REJECTIONS_PASS',flush=True)
            # End-to-end local integration through the owning mount setup and
            # root synchronization. No provider traffic, new VM or old suite.
            image,ident=fixture_image(local,end)
            live=setup_views(volume,writer,GEN,inputs,end)
            aliases=[alias for _,alias in inputs]
            mids=t.qualify_views(volume,writer,GEN,inputs,aliases+[scratch])
            assert len(mids)==4 and mids[0]==mid
            for src,dst in inputs:
                assert os.path.samefile(src,dst) and os.statvfs(dst).f_flag & os.ST_RDONLY
            assert os.path.samefile(writer,visible/prefix(GEN))
            seal,count=publish_scoped(writer,GEN,ident,image,SIZE,CAP,PLAN.remote_bytes,end,10,
                scratch=scratch,capacity=PLAN,volume=volume,inputs=inputs,producer_roots=aliases+[scratch])
            assert 0<count<=CAP
            for target in reversed(live):cmd('umount',str(target))
            live=()
            restored=local/'restored.ext4'
            assert recover(Reader(visible/prefix(GEN)),GEN,ident,seal,restored,SIZE,CAP,end,expected_count=count)==count
            assert hash_image(restored,SIZE,end)==ident['prepared_source_sha256']
            assert not (hidden/prefix(GEN)).exists()
            assert (hidden/'receipt').read_bytes()==b'hidden original'
            assert (visible/'receipt').read_bytes()==b'visible retained'
            for n in ('a','b'):assert (visible/n/'receipt').read_bytes()==n.encode()
            print('STACKED_ROOT_SCOPED_PUBLICATION_AND_EXACT_LOCAL_RECOVERY_PASS; PROVIDER_UNVERIFIED',flush=True)
        finally:
            for target in reversed(live):cmd('umount',str(target))
            for target in reversed(mounts):cmd('umount',str(target))

if __name__=='__main__':main()
