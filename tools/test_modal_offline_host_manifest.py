"""Execute exact manifest validator before and after fix in a minimal chroot."""
from pathlib import Path
import hashlib
import os
import re
import shutil
import subprocess
import tempfile

BASE='c2db9b895742f740f0a4b8e6e550a5e4f269b5d5'
SCRIPT='tools/modal_offline_host.sh'
ROOT=Path(__file__).resolve().parent.parent
def section(src):
    start=src.index('\n',src.index('base="$(dpkg-query'))
    end=src.index('[[ "$(df --output=avail',start)
    return src[start:end]
def run(root,source):
    script='set -euo pipefail\nbase='+'a'*64+'\ndonor=/donor\n'+section(source)+'\nprintf "MANIFEST_VALIDATED bytes=%s count=%s\\n" "$total" "${#packages[@]}"\n'
    # The script is read as a regular file: no proc, fd alias or device exposure.
    (root/'verify.sh').write_text(script)
    return subprocess.run(['chroot',str(root),'/bin/bash','/verify.sh'],capture_output=True,text=True,timeout=10,env={'PATH':'/bin:/usr/bin'})
def main():
    assert os.geteuid()==0
    old=subprocess.check_output(['git','-C',str(ROOT),'show',BASE+':'+SCRIPT],text=True,timeout=15)
    new=(ROOT/SCRIPT).read_text()
    with tempfile.TemporaryDirectory(prefix='andarium-host-manifest-') as td:
        root=Path(td)
        (root/'dev').mkdir()
        donor=root/'donor';donor.mkdir()
        for name in ('bash','stat','sha256sum','cut','tail','find','wc'):
            path=Path(shutil.which(name))
            target=root/'bin'/name;target.parent.mkdir(exist_ok=True)
            shutil.copy2(path,target)
            libs=subprocess.check_output(['ldd',str(path)],text=True)
            for lib in re.findall(r'(?:=>\s+|^\s*)(/[^\s]+)\s+\(',libs,re.M):
                dest=root/lib.lstrip('/');dest.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(lib,dest)
        assert not (root/'dev/fd').exists() and not (root/'proc').exists()
        raw=b'fixture-package';(donor/'fixture.deb').write_bytes(raw)
        digest=hashlib.sha256(raw).hexdigest()
        header='andarium-host-v1 '+'a'*64+' '+str(len(raw))+'\n'
        row=f'{digest} {len(raw)} fixture.deb\n'
        manifest=donor/'manifest.txt';manifest.write_text(header+row)
        before=run(root,old)
        assert before.returncode!=0 and '/dev/fd/' in before.stderr,before.stderr
        after=run(root,new)
        assert after.returncode==0 and f'MANIFEST_VALIDATED bytes={len(raw)} count=1' in after.stdout,after.stderr
        for bad in (header+row.replace(digest,'0'*64),header+row+row,header+row.replace('fixture.deb','../fixture.deb'),header+row.rstrip()+' extra\n',header):
            manifest.write_text(bad)
            assert run(root,new).returncode!=0,bad
        manifest.write_text(header+row)
        (donor/'unexpected.deb').write_bytes(b'x')
        assert run(root,new).returncode!=0
        (donor/'unexpected.deb').unlink()
        assert run(root,new).returncode==0
    print('ACTUAL_CHROOT_NO_DEV_FD_MANIFEST_REPRODUCTION_AND_FIX_PASS; NO_PROVIDER_ACCESS',flush=True)
if __name__=='__main__':main()
