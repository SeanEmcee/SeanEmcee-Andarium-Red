"""Guest-only preflight and original preparation for one externally bounded VM."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
from time import monotonic

from modal_changed_layer import attach, detach, mounted, remaining, validate_preparation_layer, GIB, readonly_mount
from modal_isolated_prepare import prepare_detached, CANDIDATE, ROOT_SEAL
from modal_clean_host_root import PREFIX as ROOT_PREFIX, verify as verify_root
from modal_retained_prepare import ROOT as DEPS_PREFIX, inspect_mount
from modal_offline_repo import Guard, check_git_root, verify_manifest_entry, read_bounded_file
from modal_offline_producer import REPO, REPO_TREE
from modal_existing_input_evidence import pins, MANIFEST, CAP
from modal_restored_base_verify import verify_projects

RETAINED=Path('/retained')
ROOT_INPUT=RETAINED/ROOT_PREFIX.rstrip('/')
DEPS=RETAINED/DEPS_PREFIX.rstrip('/')
DONOR=RETAINED/'aosp17'
BASE=Path('/base-source')
LOWER=Path('/andarium-lower')
BACKING=Path('/andarium-layer')
HOSTROOT=Path('/andarium-debian')
IMAGE=Path('/andarium-prep/changed.ext4')
SIZE=8*GIB
LFS=GIB
GIT=512*1024**2


def preflight(seconds):
    end=monotonic()+seconds
    if os.geteuid()!=0 or os.uname().machine!='x86_64':
        raise ValueError('exclusive x86_64 root VM required')
    print('GUEST_PREFLIGHT_ROOT_ARCH_PASS',flush=True)
    effective=readonly_mount(RETAINED)
    print('GUEST_RETAINED_EFFECTIVE_READ_ONLY_MOUNT_ID='+str(effective[0]),flush=True)
    def verify_views():
        if readonly_mount(RETAINED)!=effective:
            raise ValueError('retained effective mount changed during receipt verification')
    preflight_inputs(end,ROOT_INPUT,DEPS,RETAINED/MANIFEST,verify_views)


def preflight_inputs(end,root_input,deps,manifest,verify_views):
    """Shared original preflight; caller must establish exact immutable views."""
    if not mounted(BASE):
        raise ValueError('actual pinned source image mount missing')
    print('GUEST_PREFLIGHT_MOUNT_VISIBILITY_PASS',flush=True)
    for name in ('mount','umount','losetup','mkfs.ext4','e2fsck','unshare','chroot','setpriv','tar','git'):
        if not shutil.which(name):
            raise ValueError('actual outer guest tool absent: '+name)
    print('GUEST_PREFLIGHT_OUTER_TOOLS_PASS',flush=True)
    for p in (LOWER,BACKING,CANDIDATE,IMAGE.parent):
        p.mkdir(parents=True,exist_ok=False)
    subprocess.run(['mount','--bind',str(BASE),str(LOWER)],check=True,timeout=remaining(end))
    subprocess.run(['mount','-o','remount,bind,ro',str(LOWER)],check=True,timeout=remaining(end))
    if not os.statvfs(LOWER).f_flag & os.ST_RDONLY:
        raise ValueError('original lower is writable')
    print('GUEST_PREFLIGHT_LOWER_READ_ONLY_PASS',flush=True)
    if inspect_mount(deps) is None:
        raise ValueError('retained dependency baseline missing')
    verify_root(root_input,Guard(max(1,int(remaining(end))),1),published_seal=ROOT_SEAL)
    verify_views()
    print('GUEST_PREFLIGHT_INPUT_RECEIPTS_PASS',flush=True)
    # Real lower control identities and project roots, not a synthetic mount.
    guard=Guard(max(1,int(remaining(end))),LFS)
    expected=pins(read_bounded_file(manifest,CAP))
    if verify_projects(LOWER,expected,timeout=guard.remaining())!=1239:
        raise ValueError('original lower project identity mismatch')
    control=LOWER/'.repo'
    check_git_root(guard,control/'repo',control,REPO,REPO_TREE)
    verify_manifest_entry(guard,control,control/'manifests')
    print('GUEST_PREFLIGHT_PINNED_PROJECTS_PASS',flush=True)
    # Exact filesystem capacity and mount behavior with the actual lower.
    attach(LOWER,IMAGE,BACKING,CANDIDATE,SIZE,end,fresh=True)
    validate_preparation_layer(LOWER,IMAGE,BACKING,CANDIDATE,SIZE,end,LFS,GIT)
    print('GUEST_PREFLIGHT_LAYER_ATTACH_PASS',flush=True)
    # Fresh mount of the same real layer over the same immutable lower.
    detach(BACKING,CANDIDATE,IMAGE,SIZE,end)
    attach(LOWER,IMAGE,BACKING,CANDIDATE,SIZE,end,fresh=False)
    validate_preparation_layer(LOWER,IMAGE,BACKING,CANDIDATE,SIZE,end,LFS,GIT)
    # A private network/PID/mount namespace must work before original producer.
    subprocess.run(['unshare','--mount','--net','--pid','--fork','--kill-child=SIGKILL',
                    '--propagation','private','/bin/true'],check=True,timeout=remaining(end))
    print('ACTUAL_MODAL_MOUNT_AND_CAPACITY_PREFLIGHT_PASS',flush=True)

    verify_views()

def prepare(seconds):
    ident=prepare_detached(ROOT_INPUT,HOSTROOT,LOWER,IMAGE,BACKING,CANDIDATE,DEPS,DONOR,
                           SIZE,monotonic()+seconds,LFS,GIT,companion_donor=RETAINED)
    print('FINAL_DETACHED_IDENTITY='+json.dumps(ident,sort_keys=True,separators=(',',':')),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('mode',choices=('preflight','prepare'))
    p.add_argument('--seconds',type=int,required=True)
    a=p.parse_args()
    if not 0<a.seconds<=1800:
        p.error('explicit bounded time required')
    (preflight if a.mode=='preflight' else prepare)(a.seconds)
