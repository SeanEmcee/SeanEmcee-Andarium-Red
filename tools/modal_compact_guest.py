"""Compact guest mount setup for an already-authorized isolated VM.

No provider SDK, launcher, allocation, network, or CLI entry. The caller
must have independently established exclusive writer and hard timeout.
"""
from pathlib import Path
from time import monotonic
import os
import subprocess

from modal_changed_layer import remaining, real_directory, nonoverlap, mounted
from modal_checkpoint_transport import prefix
from modal_compact_topology import mount_identity, reject_nested, qualify_views
from modal_compact_runtime import prepare_publish, PhaseBudget, VOLUME_MOUNT, pack_view
from modal_offline_repo import Guard, verify_pack_input
from modal_compact_completion import admit
from modal_companion_sources import PINS as COMPANION_PINS
from modal_prepare_guest import (BASE, LOWER, BACKING, CANDIDATE, HOSTROOT,
    IMAGE, SIZE, LFS, GIT, ROOT_PREFIX, DEPS_PREFIX, MANIFEST, preflight_inputs)
from modal_isolated_prepare import TOOLS

def command(deadline,*args):
    subprocess.run(args,check=True,stdin=subprocess.DEVNULL,timeout=remaining(deadline))


def setup_views(volume,writer,generation,inputs,deadline):
    """Bind exact existing donors RO and create just one fresh writer scope.

    No root aliases or recursive binds. Failed generations remain consumed;
    cleanup is limited to local mount views, never retained provider paths.
    """
    if os.geteuid()!=0 or not generation.startswith('layer-compact-'):
        raise ValueError('exclusive compact root guest required')
    real_directory(volume)
    mid=mount_identity(volume,readonly=False,provider_root=True)
    reject_nested(volume)
    origin=volume/prefix(generation).rstrip('/')
    donors=[src for src,_ in inputs]
    targets=[dst for _,dst in inputs]+[writer]
    if not donors or any(not p.is_relative_to(volume) or p==volume for p in donors):
        raise ValueError('exact retained subtree required')
    nonoverlap(origin,*donors)
    nonoverlap(volume,*targets)
    for p in donors:
        real_directory(p)
    for target in targets:
        real_directory(target.parent)
        if target.exists() or target.is_symlink():
            raise FileExistsError('local view target already exists')
    # Refuse incomplete delivery before creating a generation. The producer
    # rechecks the exact same bytes after the chroot's second read-only bind.
    origin_pack,alias_pack=pack_view(volume)
    if any(src==origin_pack or dst==alias_pack for src,dst in inputs):
        if inputs.count((origin_pack,alias_pack))!=1:
            raise ValueError('pack view redirected')
        if {p.name for p in origin_pack.iterdir()}!={'objects'}:
            raise ValueError('unexpected V5 pack delivery contents')
        guard=Guard(240,1)
        guard.deadline=min(deadline,guard.deadline)
        verify_pack_input(guard,origin_pack/'objects')
    # Recheck the externally admitted root immediately before generation writes.
    if mount_identity(volume,readonly=False,provider_root=True)!=mid:
        raise ValueError('provider root mount changed before generation creation')
    reject_nested(volume)
    # Parent directories only; never replace or delete a prior generation.
    for part in (volume/'andarium-build-checkpoints',volume/'andarium-build-checkpoints/v1'):
        part.mkdir(exist_ok=True)
        real_directory(part)
    origin.mkdir(mode=0o700,exist_ok=False)
    live=[]
    try:
        for src,dst,ro in [(p,q,True) for p,q in inputs]+[(origin,writer,False)]:
            remaining(deadline)
            dst.mkdir(mode=0o700,exist_ok=False)
            command(deadline,'mount','--bind',str(src),str(dst))
            live.append(dst)
            if ro:
                command(deadline,'mount','-o','remount,bind,ro,nodev,nosuid',str(dst))
            mount_identity(dst,readonly=ro)
            reject_nested(dst)
            if not os.path.samefile(src,dst):
                raise ValueError('actual local view identity differs')
        if mount_identity(volume,readonly=False,provider_root=True)!=mid:
            raise ValueError('provider root mount changed')
        return tuple(live)
    except BaseException:
        # Do not force/lazy unmount, delete provider data, or retry publication.
        for dst in reversed(live):
            command(deadline,'umount',str(dst))
        raise


def layout(volume,views):
    root=views/'root-input'; deps=views/'deps'; donor=views/'aosp-donor'
    gitdirs={name:views/('git-'+name) for name in COMPANION_PINS}
    inputs=[(volume/ROOT_PREFIX.rstrip('/'),root),(volume/DEPS_PREFIX.rstrip('/'),deps),
            (volume/'aosp17',donor)]
    inputs.extend((volume/pin[0],gitdirs[name]) for name,pin in COMPANION_PINS.items())
    return root,deps,donor,gitdirs,inputs


def protected_layout(volume,views):
    root,deps,donor,gitdirs,inputs=layout(volume,views)
    return root,deps,donor,gitdirs,[*inputs,pack_view(volume)]


def run_guest(*,volume,views,writer,scratch,generation,plan,evidence,budget,deadline):
    if os.geteuid()!=0 or os.uname().machine!='x86_64':
        raise ValueError('exclusive x86_64 root VM required')
    if type(budget) is not PhaseBudget:
        raise ValueError('explicit phase budget required')
    admit(plan,evidence,deadline)
    prep_end,publish_end=budget.cutoff(deadline)
    # Preflight uses the original project and layer checks and has its own
    # bounded reservation before the minimum producer phase.
    preflight_end=min(prep_end-600, monotonic()+240)
    remaining(preflight_end)
    if volume!=Path(VOLUME_MOUNT):
        raise ValueError('exact configured provider root required')
    real_directory(views)
    real_directory(scratch)
    nonoverlap(volume,views,scratch,writer,IMAGE.parent,HOSTROOT,LOWER,BACKING,CANDIDATE,TOOLS)
    root,deps,donor,gitdirs,inputs=protected_layout(volume,views)
    live=setup_views(volume,writer,generation,inputs,preflight_end)
    try:
        def check_views():
            for src,alias in inputs:
                mount_identity(alias,readonly=True)
                if not os.path.samefile(src,alias):
                    raise ValueError('retained view changed')
        # Original immutable manifest is read by the outer controller only,
        # and the existing pinned manifest SHA is still mandatory.
        manifest=volume/MANIFEST
        check_views()
        preflight_inputs(preflight_end,root,deps,manifest,check_views)
        budget.cutoff(deadline)
        producer_roots=[alias for _,alias in inputs]+[LOWER,BACKING,CANDIDATE,TOOLS]
        result=prepare_publish(volume=volume,writer=writer,generation=generation,
            inputs=inputs,producer_roots=producer_roots,root_input=root,hostroot=HOSTROOT,
            lower=LOWER,image=IMAGE,backing=BACKING,candidate=CANDIDATE,deps=deps,donor=donor,
            companion_gitdirs=gitdirs,scratch=scratch,plan=plan,evidence=evidence,budget=budget,
            deadline=deadline,size=SIZE,lfs=LFS,git=GIT)
        remaining(publish_end)
        return result
    finally:
        # Cleanup belongs to the writer phase, not the independent reader.
        # Failure to unmount within the reserved phase invalidates the result.
        for dst in reversed(live):
            command(publish_end,'umount',str(dst))
        remaining(publish_end)
