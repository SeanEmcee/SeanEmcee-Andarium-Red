"""Targeted regression for actual kernel mount option reporting."""
from pathlib import Path
import os
import subprocess
import tempfile
from time import monotonic
from modal_changed_layer import (attach,detach,mounted,mount_record,overlay_defaults,
                                 verify_overlay_options,run)
def reject(fn):
    try: fn()
    except ValueError: return
    raise AssertionError('incompatible effective option accepted')
def main():
    with tempfile.TemporaryDirectory(prefix='andarium-mount-options-',dir='/tmp') as tmp:
        root=Path(tmp)
        for name in ('original','lower','backing','merged'):
            (root/name).mkdir()
        original,lower,backing,merged=(root/n for n in ('original','lower','backing','merged'))
        (original/'sentinel').write_bytes(b'unchanged')
        os.link(original/'sentinel',original/'linked')
        deadline=monotonic()+90
        run(deadline,'mount','--bind',str(original),str(lower))
        run(deadline,'mount','-o','remount,bind,ro',str(lower))
        image=root/'layer.ext4'
        size=64*1024**2
        try:
            attach(lower,image,backing,merged,size,deadline,fresh=True)
            m=mount_record(merged)
            assert m is not None and m[1]==b'overlay'
            defaults=overlay_defaults()
            verify_overlay_options(m[3],lower,backing/'upper',backing/'work',defaults)
            print('ACTUAL_KERNEL_OVERLAY_OPTIONS='+m[3].decode(),flush=True)
            print('ACTUAL_KERNEL_OVERLAY_DEFAULTS='+str(defaults),flush=True)
            old={b'index=on',b'redirect_dir=off',b'metacopy=off'}
            assert not old.issubset(set(m[3].split(b','))), 'expected old literal check to reject actual mount'
            # Actual mount with stronger nofollow semantics must preserve lower hardlinks.
            (merged/'sentinel').write_bytes(b'updated')
            assert (merged/'linked').read_bytes()==b'updated'
            assert os.path.samefile(merged/'sentinel',merged/'linked')
            base=b'rw,lowerdir='+os.fsencode(lower)+b',upperdir='+os.fsencode(backing/'upper')+b',workdir='+os.fsencode(backing/'work')
            safe={b'index':b'on',b'redirect_dir':b'nofollow',b'metacopy':b'off',b'nfs_export':b'off'}
            verify_overlay_options(base,lower,backing/'upper',backing/'work',safe)
            for key,bad in ((b'index',b'off'),(b'redirect_dir',b'follow'),(b'metacopy',b'on'),(b'nfs_export',b'on')):
                reject(lambda:verify_overlay_options(base,lower,backing/'upper',backing/'work',safe|{key:bad}))
                reject(lambda:verify_overlay_options(base+b','+key+b'='+bad,lower,backing/'upper',backing/'work',safe))
            reject(lambda:verify_overlay_options(base+b',volatile',lower,backing/'upper',backing/'work',safe))
            reject(lambda:verify_overlay_options(base+b',index=on,index=off',lower,backing/'upper',backing/'work',safe))
            detach(backing,merged,image,size,deadline)
            assert (original/'sentinel').read_bytes()==b'unchanged'
        finally:
            for target in (merged,backing,lower):
                if mounted(target): subprocess.run(['umount',str(target)],check=True,timeout=10)
                assert not mounted(target)
    print('ACTUAL_KERNEL_OPTION_REPORTING_REGRESSION_PASS; NO_PROVIDER_ACCESS',flush=True)
if __name__=='__main__': main()
