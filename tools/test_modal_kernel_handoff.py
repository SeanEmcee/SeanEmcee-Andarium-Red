"""Actual sealed release + original producer dual verifier, no Modal access."""
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile

from modal_offline_kernel import KERNEL_NAME, install_kernel
from modal_isolated_prepare import kernel_artifact_path

PIN='9c8ef6179fc2eac39b206f6afdd2beff350aa999'
BLOB='a32e36e1f7cc2a4757c73412c15ea391231c97bc'
REL='scripts/build_red_android17_proof.sh'

def reject(fn,kind):
    try:
        fn()
    except kind:
        return
    raise AssertionError('unsafe artifact path accepted')

def main(archive,kernarium,work):
    repo=Path(__file__).resolve().parent.parent
    raw=subprocess.check_output(['git','-C',str(repo),'show',PIN+':'+REL],timeout=10)
    assert hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()==BLOB
    script=raw.decode()
    start='# The binary must be for the tracked Android tree, bridge ABI and page size.'
    end='# A split build must use the same reviewed source and variant in both phases.'
    assert script.count(start)==script.count(end)==1
    block=script[script.index(start):script.index(end)]
    assert block.count('verify-kernel-artifact.py')==2
    def original(artifact):
        return subprocess.run(['bash','-euc', 'kernarium="$1"; artifact="$2";\n'+block,
                               'original-verifier',str(kernarium),str(artifact)],
                               stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=30)
    with tempfile.TemporaryDirectory(prefix='kernel-handoff-',dir=work) as temp:
        companions=Path(temp).resolve()
        dest=kernel_artifact_path(companions,installed=False)
        assert dest.name==KERNEL_NAME
        reject(lambda:install_kernel(archive,companions/'kernel',kernarium,10),ValueError)
        install_kernel(archive,dest,kernarium,60)
        reject(lambda:kernel_artifact_path(companions,installed=False),FileExistsError)
        restored=kernel_artifact_path(companions,installed=True)
        assert restored==dest
        for mode,path in [('prepare',dest),('recovery',restored)]:
            result=original(path)
            assert result.returncode==0,result.stdout
            print('ACTUAL_ORIGINAL_KERNEL_HANDOFF_PASS mode='+mode,flush=True)
        # Exact old post-publication layout: same sealed bytes, wrong basename.
        legacy=companions/'kernel'
        dest.rename(legacy)
        failed=original(legacy)
        assert failed.returncode!=0 and 'artifact directory basename differs from its manifest' in failed.stdout,failed.stdout
        reject(lambda:kernel_artifact_path(companions,installed=True),ValueError)
        reject(lambda:kernel_artifact_path(companions,installed=False),ValueError)
        legacy.rename(dest)
        assert original(kernel_artifact_path(companions,installed=True)).returncode==0
        print('ACTUAL_LEGACY_RENAMED_KERNEL_REPRODUCED_AND_REJECTED; NO_PROVIDER_ACCESS',flush=True)

if __name__=='__main__':
    main(*(Path(p).resolve(strict=True) for p in sys.argv[1:]))
