"""Real kernel-level overlay, bounded transport and fresh layer recovery.

New mechanism qualification only; no claim about Modal mount capability,
full source preparation capacity or full-tree recovery duration.
"""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
from time import monotonic
from modal_changed_layer import attach, detach, hash_image, capture, recover, run, mounted
from modal_checkpoint_transport import PINS, ScopedMountStore, MANIFEST_CAP

def main():
    size=64*1024**2
    deadline=monotonic()+170
    with tempfile.TemporaryDirectory(prefix='andarium-layer-',dir='/tmp') as td:
        root=Path(td)
        for name in ('original','lower','backing','merged','store'):
            (root/name).mkdir()
        original,lower,backing,merged,store=(root/x for x in ('original','lower','backing','merged','store'))
        (original/'keep').write_bytes(b'unchanged original')
        (original/'delete').write_bytes(b'lower-only deleted file')
        os.link(original/'keep',original/'original-hard')
        (original/'directory').mkdir()
        (original/'directory'/'old').write_bytes(b'lower child')
        run(deadline,'mount','--bind',str(original),str(lower))
        run(deadline,'mount','-o','remount,bind,ro',str(lower))
        image=root/'changed.ext4'
        restored=root/'restored.ext4'
        try:
            attach(lower,image,backing,merged,size,deadline,fresh=True)
            (merged/'keep').write_bytes(b'modified')
            assert (merged/'original-hard').read_bytes()==b'modified'
            assert os.path.samefile(merged/'keep',merged/'original-hard')
            (backing/'companions'/'input-receipt').write_bytes(b'companion state')
            (merged/'delete').unlink()
            (merged/'directory'/'old').unlink()
            (merged/'directory').rmdir()
            (merged/'directory').mkdir()
            (merged/'directory'/'new').write_bytes(b'new child')
            os.link(merged/'keep',merged/'hard')
            (merged/'sym').symlink_to('keep')
            os.chmod(merged/'keep',0o751)
            os.utime(merged/'keep',ns=(1700000000123456789,1700000000123456789))
            assert (original/'keep').read_bytes()==b'unchanged original'
            assert (original/'delete').is_file()
            detach(backing,merged,image,size,deadline)
            ident=PINS|{'phase':'source-prepared','prepared_source_sha256':hash_image(image,size,deadline),
                        'kernel_sha256':hashlib.sha256(b'test only kernel identity').hexdigest(),
                        'toolchain_sha256':hashlib.sha256(b'test only toolchain identity').hexdigest()}
            generation='layer-kernel-test'
            with ScopedMountStore(store,generation,size+MANIFEST_CAP+128*4096) as writer:
                seal=capture(writer,generation,ident,image,size,size+MANIFEST_CAP+128*4096,deadline)
                class Reader:
                    def read(self,path):
                        # fresh open and exact read from published files
                        name=path.rsplit('/',1)[-1]
                        with (store/name).open('rb') as f:
                            while b:=f.read(1024**2):
                                yield b
                recover(Reader(),generation,ident,seal,restored,size,deadline)
            attach(lower,restored,backing,merged,size,deadline,fresh=False)
            assert (merged/'keep').read_bytes()==b'modified'
            assert not (merged/'delete').exists()
            assert not (merged/'directory'/'old').exists()
            assert (merged/'directory'/'new').read_bytes()==b'new child'
            assert os.path.samefile(merged/'keep',merged/'original-hard')
            assert (backing/'companions'/'input-receipt').read_bytes()==b'companion state'
            assert os.path.samefile(merged/'keep',merged/'hard')
            assert (merged/'sym').readlink()==Path('keep')
            assert (merged/'keep').stat().st_mode&0o777==0o751
            assert (merged/'keep').stat().st_mtime_ns==1700000000123456789
            detach(backing,merged,restored,size,deadline)
            assert (original/'keep').read_bytes()==b'unchanged original'
            assert (original/'delete').is_file()
            assert (original/'directory'/'old').is_file()
            assert (original/'original-hard').read_bytes()==b'unchanged original'
        finally:
            # Test process lives inside private mount namespace. No force or
            # lazy unmount; don't conceal actual failure.
            for target in (merged,backing,lower):
                if mounted(target):
                    subprocess.run(['umount',str(target)],check=True,timeout=10)
                assert not mounted(target)
    print('ACTUAL_KERNEL_OVERLAY_CHANGED_LAYER_TRANSPORT_REMOUNT_AND_CLEANUP_PASS bytes='+str(size),flush=True)

if __name__=='__main__':
    main()
