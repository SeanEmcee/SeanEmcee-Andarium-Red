"""Reproduce the actual stacked mount rejection on a real Linux kernel."""
import os
from pathlib import Path
import subprocess
import tempfile
from unittest.mock import patch
from modal_changed_layer import (mount_rows,mount_record,readonly_mount,
                                 descriptor_mount_id,select_mount)

def reject(fn,why):
    try: fn()
    except ValueError as e:
        print('EXPECTED_REJECTION '+why+': '+str(e),flush=True)
        return
    raise AssertionError('unexpected admission: '+why)

def cmd(*args):
    subprocess.run(args,check=True,timeout=10)

def main():
    with tempfile.TemporaryDirectory(prefix='andarium-stacked-',dir='/tmp') as tmp:
        root=Path(tmp)
        for name in ('first','second','visible'):
            (root/name).mkdir()
        a,b,t=(root/n for n in ('first','second','visible'))
        (a/'receipt').write_bytes(b'hidden original')
        (b/'receipt').write_bytes(b'visible retained input')
        depth=0
        try:
            cmd('mount','--bind',str(a),str(t)); depth+=1
            cmd('mount','--bind',str(b),str(t)); depth+=1
            cmd('mount','-o','remount,bind,ro',str(t))
            rows=mount_rows(t)
            assert len(rows)==2, rows
            # Prior strict behavior reproduces the exact provider exception.
            reject(lambda:mount_record(t),'prior stacked mount rejection')
            row=readonly_mount(t)
            assert row in rows and len([r for r in rows if r[0]==row[0]])==1
            fd=os.open(t,os.O_PATH|os.O_DIRECTORY)
            try: assert descriptor_mount_id(fd)==row[0]
            finally: os.close(fd)
            assert (t/'receipt').read_bytes()==b'visible retained input'
            assert os.statvfs(t).f_flag & os.ST_RDONLY
            print('ACTUAL_STACKED_READONLY_EFFECTIVE_MOUNT_ID='+str(row[0]),flush=True)
            reject(lambda:select_mount(rows,0,t),'missing effective identity')
            reject(lambda:select_mount(rows+(row,),row[0],t),'duplicate effective identity')
            with patch('modal_changed_layer.mount_rows',side_effect=[rows,rows[:1]]):
                reject(lambda:readonly_mount(t),'changing mount table')
            reject(lambda:readonly_mount(t/'receipt'),'not a directory')
            # A writable top must fail even if a hidden mount is read-only.
            cmd('mount','-o','remount,bind,rw',str(t))
            cmd('umount',str(t)); depth-=1
            cmd('mount','-o','remount,bind,ro',str(t))
            cmd('mount','--bind',str(b),str(t)); depth+=1
            assert not os.statvfs(t).f_flag & os.ST_RDONLY
            reject(lambda:readonly_mount(t),'writable top over read-only hidden mount')
            cmd('umount',str(t)); depth-=1
            assert readonly_mount(t)[0]==mount_rows(t)[0][0]
            assert (t/'receipt').read_bytes()==b'hidden original'
        finally:
            while depth:
                cmd('umount',str(t)); depth-=1
            assert mount_rows(t)==()
        assert (a/'receipt').read_bytes()==b'hidden original'
        assert (b/'receipt').read_bytes()==b'visible retained input'
    print('ACTUAL_STACKED_READONLY_MOUNT_REGRESSION_PASS; NO_PROVIDER_ACCESS',flush=True)
if __name__=='__main__': main()
