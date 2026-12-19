"""Check Repo's semaphore prerequisite in the sealed Debian filesystem.
Run under unshare in a disposable hosted job, with no Modal credentials.
The Python interpreter is the runner's, preloaded before chroot.
"""
import multiprocessing
import multiprocessing.synchronize
import os
from pathlib import Path
import sys
from time import monotonic
from modal_v5_compile import require, mount_sync_shm, verify_sync_ipc
from modal_clean_host_root import stage, encode
from modal_isolated_prepare import ROOT_SEAL
import hashlib


def exercise(root):
    pid = os.fork()
    if not pid:
        try:
            os.chroot(root)
            os.chdir('/')
            verify_sync_ipc()
        except FileNotFoundError as exc:
            print('EVENT_ENOENT', exc.errno, flush=True)
            os._exit(42)
        except BaseException as exc:
            print('EVENT_FAILURE', type(exc).__name__, flush=True)
            os._exit(1)
        os._exit(0)
    return os.waitstatus_to_exitcode(os.waitpid(pid,0)[1])


if __name__=='__main__':
    require(os.getpid()==1 and os.geteuid()==0,'isolated PID 1 required')
    donor, root = map(Path,sys.argv[1:])
    receipt = stage(donor,root,105)
    require(hashlib.sha256(encode(receipt)).hexdigest()==ROOT_SEAL, 'root receipt')
    shm = root/'dev/shm'
    missing = not os.path.lexists(shm)
    before = exercise(root)
    print('BASE_DEV_SHM_MISSING',missing,'EVENT_STATUS',before,flush=True)
    require((missing and before==42) or (not missing and before==0),'unexpected baseline')
    mount_sync_shm(root,monotonic()+10)
    require(exercise(root)==0 and not any(shm.iterdir()),'event or cleanup')
    print('PRIVATE_REPO_IPC_VERIFIED')
