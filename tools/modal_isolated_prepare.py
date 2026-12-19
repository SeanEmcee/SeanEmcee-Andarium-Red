"""Execute original source-only preparation in the independently pinned Debian root.

The outer executor must supply reviewed immutable mounts, verified companion
source checkouts, provider network/timeout/cost safeguards, measured persistent
reservation and a dedicated scoped writer. This is a guest-side controller,
not a provider launcher. No full-tree copy, automatic retries or compilation.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
from time import monotonic

from modal_changed_layer import (attach, detach, validate_preparation_layer,
                                 hash_image, publish_detached, remaining,
                                 real_directory, mounted, nonoverlap, GIB)
from modal_checkpoint_transaction import Reservation
from modal_checkpoint_transport import PINS, identity, prefix, SHA
from modal_qualification_admission import ROOT_IMAGE
from modal_clean_host_root import stage, BASELINE
from modal_dependency_ingress import HOST_SEAL, encode
from modal_retained_prepare import inspect_mount, SEAL, AUX_BYTES, AUX_SEAL
from modal_offline_kernel import KERNEL_SHA, KERNEL_NAME, install_kernel
from modal_offline_producer import execute
from modal_checkpoint_stage import check_prepared
from modal_offline_repo import Guard, check_git_root, read_bounded_file

ROOT_SEAL='734726ecb6634ece2097757db6a5bf720013b2ac12c4a37719678990e21ceecd'
CANDIDATE=Path('/work/aosp17')
COMPANIONS=Path('/work/companions')
DEPS=Path('/inputs')
DONOR=Path('/donor')
TOOLS=Path('/andarium-tools')
PACK_INPUT=Path('/andarium-v5-input')
RECEIPT='prepared-inputs.json'
FORMAT='-f=${Package}\t${Version}\t${Architecture}\t${db:Status-Abbrev}\n'
ENV={'PATH':'/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin',
     'HOME':'/root','LANG':'C.UTF-8','LC_ALL':'C.UTF-8','PYTHONDONTWRITEBYTECODE':'1'}


def kernel_artifact_path(companions,*,installed):
    """Same canonical kernel identity for preparation and restored verification."""
    real_directory(companions)
    legacy=companions/'kernel'
    if legacy.exists() or legacy.is_symlink():
        raise ValueError('legacy renamed kernel artifact present')
    artifact=companions/KERNEL_NAME
    if installed:
        return real_directory(artifact)
    if artifact.exists() or artifact.is_symlink():
        raise FileExistsError('canonical kernel artifact already present')
    return artifact


def verify_immutable_inputs(*paths):
    """Check original canonical donor paths, not just their chroot binds."""
    for path in paths:
        real_directory(path)
        if not os.statvfs(path).f_flag & os.ST_RDONLY:
            raise ValueError('original immutable input is writable: '+str(path))


def exact_mount(src,dest,deadline,*,readonly):
    real_directory(src)
    dest.mkdir(parents=True,exist_ok=True)
    real_directory(dest)
    if mounted(dest) or any(dest.iterdir()):
        raise ValueError('nonempty or already mounted chroot bind target')
    subprocess.run(['mount','--bind',str(src),str(dest)],check=True,timeout=remaining(deadline))
    if readonly:
        subprocess.run(['mount','-o','remount,bind,ro,nodev,nosuid',str(dest)],
                       check=True,timeout=remaining(deadline))
    if not mounted(dest) or bool(os.statvfs(dest).f_flag & os.ST_RDONLY)!=readonly:
        raise ValueError('chroot bind mount access differs')


def child_setup(hostroot,candidate,companions,deps,donor,tools,seconds,lfs,git,*,verify=False):
    """Exec as PID 1 of a private PID/mount/network namespace."""
    end=monotonic()+seconds
    if os.getpid()!=1:
        raise ValueError('isolated PID namespace required')
    real_directory(hostroot)
    for src,target,ro in ((candidate,CANDIDATE,False),(companions,COMPANIONS,False),
                          (deps,DEPS,True),(donor,DONOR,True),(tools,TOOLS,True)):
        exact_mount(src,hostroot/target.relative_to('/'),end,readonly=ro)
    # Bind the external sealed input only for this private producer namespace.
    verify_immutable_inputs(PACK_INPUT)
    exact_mount(PACK_INPUT,hostroot/PACK_INPUT.relative_to('/'),end,readonly=True)
    proc=real_directory(hostroot/'proc')
    subprocess.run(['mount','-t','proc','-o','nosuid,nodev,noexec','proc',str(proc)],
                   check=True,timeout=remaining(end))
    dev=real_directory(hostroot/'dev')
    for name in ('null','zero','random','urandom'):
        target=dev/name
        if target.exists() or target.is_symlink():
            raise ValueError('unexpected base device entry')
        target.touch(exist_ok=False)
        subprocess.run(['mount','--bind','/dev/'+name,str(target)],check=True,timeout=remaining(end))
    # Host-side persistence and root donor are intentionally not bound in.
    # Exec replaces namespace PID 1, leaving no host-root parent in /proc.
    command=['chroot',str(hostroot),'/usr/bin/setpriv',
             '--bounding-set=-sys_admin,-sys_chroot,-sys_ptrace,-sys_rawio,-mknod',
             '--no-new-privs','/bin/bash','-euc',
             'bash /andarium-tools/modal_offline_host.sh /inputs/host "$1"; '
             'exec python3 -B /andarium-tools/modal_isolated_prepare.py "$5" '
             '--seconds "$2" --max-lfs-bytes "$3" --max-git-bytes "$4"',
             'andarium',HOST_SEAL,str(max(1,int(remaining(end)))),str(lfs),str(git),
             '--verify-inside' if verify else '--inside']
    # unshare does not create a time namespace. Carry this absolute
    # monotonic cutoff through the shell's offline host bootstrap.
    os.execvpe(command[0],command,ENV|{'ANDARIUM_PHASE_DEADLINE':repr(end)})


def producer_guard(seconds,lfs):
    guard=Guard(seconds,lfs)
    raw=os.environ.get('ANDARIUM_PHASE_DEADLINE')
    try:
        deadline=float(raw)
    except (TypeError,ValueError):
        raise ValueError('missing original isolated phase deadline') from None
    if not math.isfinite(deadline):
        raise ValueError('invalid original isolated phase deadline')
    guard.deadline=min(guard.deadline,deadline)
    guard.remaining()
    return guard


def inside(seconds,lfs,git,*,verify=False):
    # The actual host bootstrap must have passed the exact base and package
    # checks in the unchanged shell before this entry is reached.
    guard=producer_guard(seconds,lfs)
    if os.getpid()!=1:
        raise ValueError('isolated producer must own PID namespace')
    if inspect_mount(DEPS)!=BASELINE:
        raise ValueError('retained exact host base receipt differs')
    for path in (CANDIDATE,COMPANIONS,DONOR,TOOLS):
        real_directory(path)
    for path in (DONOR,TOOLS):
        if not os.statvfs(path).f_flag & os.ST_RDONLY:
            raise ValueError('immutable input mount writable')
    red=COMPANIONS/'producer'
    kernarium=COMPANIONS/'Kernarium'
    kernel=kernel_artifact_path(COMPANIONS,installed=verify)
    proof=COMPANIONS/'proof'
    if not verify:
        check_git_root(guard,red,red,PINS['red'])
        check_git_root(guard,kernarium,kernarium,PINS['kernarium'])
    # Verify actual installed package versions from each sealed donor .deb,
    # not merely availability of commands or the caller's receipt.
    for line in (DEPS/'host/manifest.txt').read_text().splitlines()[1:]:
        name=line.split()[2]
        deb=DEPS/'host'/name
        fields=guard.run(Path('/'),'dpkg-deb','-f',str(deb),'Package','Version','Architecture').decode().splitlines()
        values=dict(x.split(': ',1) for x in fields)
        if set(values)!={'Package','Version','Architecture'}:
            raise ValueError('unexpected local package metadata')
        package=values['Package']+(':'+values['Architecture'] if values['Architecture']!='all' else '')
        actual=guard.run(Path('/'),'dpkg-query','-W','-f=${Version}\t${Architecture}\t${db:Status-Abbrev}',package).decode()
        if actual!=values['Version']+'\t'+values['Architecture']+'\tii ':
            raise ValueError('actual installed host package differs: '+package)
    from modal_offline_repo import build_tools_input
    if not verify:
        install_kernel(DEPS/'kernel.tar.gz',kernel,kernarium,int(guard.remaining()))
        with build_tools_input(guard,CANDIDATE,PACK_INPUT/'objects'):
            execute(red,kernarium,CANDIDATE,kernel,proof,DEPS/'auxiliary.tar',AUX_SEAL,AUX_BYTES,
                    int(guard.remaining()),lfs,DONOR,'retained-worktree',git)
    check_prepared(CANDIDATE.parent,phase='source-prepared')
    state=guard.run(Path('/'),'dpkg-query','-W',FORMAT)
    host=hashlib.sha256(b'\n'.join(sorted(state.splitlines()))+b'\n').hexdigest()
    if verify:
        expected={'schema':1,'pins':PINS,'dependency_seal':SEAL,'root_seal':ROOT_SEAL,
                  'kernel_archive_sha256':KERNEL_SHA,'host_package_state_sha256':host}
        if json.loads(read_bounded_file(COMPANIONS/RECEIPT,4096))!=expected:
            raise ValueError('restored actual host package receipt mismatch')
        from modal_offline_producer import verify_restored_source
        with build_tools_input(guard,CANDIDATE,PACK_INPUT/'objects'):
            verify_restored_source(red,kernarium,CANDIDATE,kernel,proof,int(guard.remaining()),lfs)
        print('ISOLATED_RESTORED_ORIGINAL_PRODUCER_PASS host='+host,flush=True)
        return
    with (COMPANIONS/RECEIPT).open('xb') as f:
        f.write(encode({'schema':1,'pins':PINS,'dependency_seal':SEAL,'root_seal':ROOT_SEAL,
                        'kernel_archive_sha256':KERNEL_SHA,'host_package_state_sha256':host}))
        f.flush()
        os.fsync(f.fileno())
    print('ISOLATED_ORIGINAL_PRODUCER_PASS host='+host,flush=True)


def run_isolated(hostroot,candidate,companions,deps,donor,prep_end,lfs,git,*,verify=False):
    tools=Path(__file__).resolve(strict=True).parent
    # The original root's package manager installs the sealed package set
    # before Python exists. All mutable source companion roots are in layer.
    cmd=['unshare','--mount','--net','--pid','--fork','--kill-child=SIGKILL','--propagation','private',
         sys.executable,'-B',str(Path(__file__).resolve()),'--child',
         '--hostroot',str(hostroot),'--candidate',str(candidate),'--companions',str(companions),
         '--deps',str(deps),'--donor',str(donor),'--tools',str(tools),
         '--seconds',str(max(1,int(remaining(prep_end)))),'--max-lfs-bytes',str(lfs),'--max-git-bytes',str(git)]
    if verify:
        cmd.append('--verify-child')
    p=subprocess.Popen(cmd,stdin=subprocess.DEVNULL,start_new_session=True,env=ENV)
    try:
        if p.wait(timeout=remaining(prep_end))!=0:
            raise RuntimeError('isolated original producer failed; no publication')
        remaining(prep_end)
    except BaseException:
        if p.poll() is None:
            os.killpg(p.pid,signal.SIGKILL)
            p.wait()
        raise


def prepare_detached(root_input,hostroot,lower,image,backing,candidate,deps,donor,
                     size,prep_end,lfs,git,*,companion_donor=None,companion_gitdirs=None):
    """Prepare and detach one bounded image; no persistence access required."""
    remaining(prep_end)
    if candidate!=CANDIDATE or os.geteuid()!=0:
        raise ValueError('exact exclusive source guest required')
    writable=(hostroot,image,backing,candidate)
    nonoverlap(*writable,root_input,lower,deps,donor)
    verify_immutable_inputs(root_input,lower,deps,donor)
    if inspect_mount(deps)!=BASELINE:
        raise ValueError('host input baseline drift')
    validate_preparation_layer(lower,image,backing,candidate,size,prep_end,lfs,git)
    companions=real_directory(backing/'companions')
    if companion_donor is not None and companion_gitdirs is not None:
        raise ValueError('ambiguous companion donor scope')
    if companion_gitdirs is not None:
        from modal_companion_sources import stage_retained_paths
        if type(companion_gitdirs) is not dict:
            raise ValueError('explicit companion donor map required')
        nonoverlap(*writable,*companion_gitdirs.values())
        verify_immutable_inputs(*companion_gitdirs.values())
        stage_retained_paths(companion_gitdirs,companions,prep_end)
        validate_preparation_layer(lower,image,backing,candidate,size,prep_end,lfs,git)
    if companion_donor is not None:
        nonoverlap(companion_donor,*writable)
        verify_immutable_inputs(companion_donor)
        # Immutable inputs may share a common read-only Volume ancestor.
        from modal_companion_sources import stage_retained
        stage_retained(companion_donor,companions,prep_end)
        # Staging consumes capacity: recheck before actual producer admission.
        validate_preparation_layer(lower,image,backing,candidate,size,prep_end,lfs,git)
    guard=Guard(max(1,int(remaining(prep_end))),lfs)
    for name,pin in (('producer',PINS['red']),('Kernarium',PINS['kernarium'])):
        check_git_root(guard,companions/name,companions/name,pin)
    kernel_artifact_path(companions,installed=False)
    if any((companions/n).exists() or (companions/n).is_symlink() for n in ('proof',RECEIPT)):
        raise ValueError('nonempty companion output')
    stage(root_input,hostroot,max(1,int(remaining(prep_end))),published_seal=ROOT_SEAL)
    verify_immutable_inputs(root_input,lower,deps,donor)
    run_isolated(hostroot,candidate,companions,deps,donor,prep_end,lfs,git)
    check_prepared(candidate.parent,phase='source-prepared')
    obj=json.loads(read_bounded_file(companions/RECEIPT,4096))
    host=obj.get('host_package_state_sha256','')
    if obj!={'schema':1,'pins':PINS,'dependency_seal':SEAL,'root_seal':ROOT_SEAL,
            'kernel_archive_sha256':KERNEL_SHA,'host_package_state_sha256':host}:
        raise ValueError('prepared input receipt differs')
    # Namespace PID 1 exited; all inner mounts and processes are gone.
    detach(backing,candidate,image,size,prep_end)
    ident=PINS|{'phase':'source-prepared','prepared_source_sha256':hash_image(image,size,prep_end),
                'kernel_sha256':KERNEL_SHA,'toolchain_sha256':host}
    identity(ident)
    print('ACTUAL_DETACHED_LAYER_IDENTITY='+encode(ident).decode().strip(),flush=True)
    return ident

def controller(root_input,hostroot,lower,image,backing,candidate,deps,donor,mount,
               generation,limits,commit_seconds,seconds,lfs,git,*,companion_donor=None):
    if not 0<seconds<=1800:
        raise ValueError('invalid total provider phase deadline')
    deadline=monotonic()+seconds
    limits.validate()
    if not generation.startswith('layer-') or limits.payload!=limits.expanded:
        raise ValueError('invalid fixed changed-layer reservation')
    nonoverlap(mount,root_input,hostroot,lower,image,backing,candidate,deps,donor)
    if not mounted(mount) or os.statvfs(mount).f_flag & os.ST_RDONLY or any(mount.iterdir()):
        raise ValueError('exclusive empty publication mount required')
    ident=prepare_detached(root_input,hostroot,lower,image,backing,candidate,deps,donor,
                           limits.payload,deadline-limits.publish_seconds,lfs,git,
                           companion_donor=companion_donor)
    seal=publish_detached(mount,generation,ident,image,limits.payload,limits,commit_seconds,deadline)
    print('LAYER_LOCAL_COMMIT_SEAL='+seal,flush=True)
    print('INDEPENDENT_PROVIDER_READBACK_AND_RESTORE_REQUIRED; NO_COMPILE_ADMISSION',flush=True)
    return ident,seal


def verify_recovery_receipts(generation,ident,seal,size,evidence,*,compact_cap=None):
    """Verify raw receipts against independently trusted successful-run pins.

    Caller must authenticate the successful workflow and obtain its trusted
    pins outside the candidate store. Matching hashes alone cannot establish
    workflow success, provider durability, or compilation eligibility.
    """
    identity(ident)
    prefix(generation)
    if generation.startswith('layer-compact-'):
        from modal_compact_completion import FAILED_COMPACT_GENERATIONS
        if generation in FAILED_COMPACT_GENERATIONS:
            raise ValueError('consumed failed compact preparation is ineligible for recovery')
    if (not generation.startswith('layer-') or generation in
        ('layer-20261204-preparation-once','layer-20261204-preparation-corrected-once')
        or ident.get('phase')!='source-prepared' or ident['kernel_sha256']!=KERNEL_SHA):
        raise ValueError('generation not eligible for original source recovery')
    if type(size) is not int or not 0<size<=8*GIB or not isinstance(seal,str) or not SHA.fullmatch(seal):
        raise ValueError('invalid recovery size or seal')
    if not isinstance(evidence,dict) or set(evidence)!={
        'source','attempt_sha256','result_sha256','attempt','result'}:
        raise ValueError('independently authenticated completion receipt required')
    source=evidence['source']
    if not isinstance(source,str) or len(source)!=40 or any(c not in '0123456789abcdef' for c in source):
        raise ValueError('invalid independently reviewed source revision')
    def checked(key,cap):
        raw=evidence[key]
        pin=evidence[key+'_sha256']
        if (not isinstance(raw,bytes) or not 0<len(raw)<=cap or
            not isinstance(pin,str) or not SHA.fullmatch(pin) or
            hashlib.sha256(raw).hexdigest()!=pin):
            raise ValueError('independent recovery receipt seal mismatch: '+key)
        obj=json.loads(raw)
        if not isinstance(obj,dict) or encode(obj)!=raw:
            raise ValueError('noncanonical recovery receipt: '+key)
        return obj
    attempt=checked('attempt',4096)
    result=checked('result',8192)
    extra={}
    result_extra={}
    if generation.startswith('layer-compact-'):
        from modal_compact_layer import validate, format_for_generation
        validate(generation,ident,size,compact_cap)
        extra={'format':format_for_generation(generation),'encoded_cap':compact_cap}
        count=result.get('encoded_bytes')
        if (type(count) is not int or not 0<count<=compact_cap or
            type(attempt.get('encoded_cap')) is not int or
            type(result.get('encoded_cap')) is not int):
            raise ValueError('invalid authenticated compact byte bounds')
        result_extra=extra|{'encoded_bytes':count}
    elif compact_cap is not None:
        raise ValueError('compact bound on legacy generation')
    attempt_extra=dict(extra)
    credit_cap='3'
    if generation.startswith('layer-compact-'):
        from modal_compact_completion import SIXTH_GEN
        if generation==SIXTH_GEN:
            from modal_compact_credit_budget import MAX_PROVIDER_SECONDS, MIN_CONTROLLER_SECONDS, validate_proof
            if type(attempt.get('provider_timeout_cap_seconds')) is not int or attempt['provider_timeout_cap_seconds']!=MAX_PROVIDER_SECONDS or type(attempt.get('timeout')) is not int or attempt['timeout']<MIN_CONTROLLER_SECONDS:
                raise ValueError('sixth preparation provider or controller duration differs')
            credit=attempt.get('credit_budget')
            if str(validate_proof(credit))!=attempt.get('compute_ceiling_usd'):
                raise ValueError('sixth preparation credit receipt differs')
            attempt_extra.update(provider_timeout_cap_seconds=MAX_PROVIDER_SECONDS,credit_budget=credit)
            credit_cap='2'
    if (set(attempt)!={'source','snapshot','root','timeout','max_credit_usd',
                      'layer_bytes','generation','compute_ceiling_usd'}|set(attempt_extra) or
        any(attempt.get(k)!=v for k,v in attempt_extra.items()) or
        attempt['source']!=source or attempt['snapshot']!=PINS['snapshot'] or
        attempt['root']!=ROOT_IMAGE or attempt['generation']!=generation or
        type(attempt['layer_bytes']) is not int or attempt['layer_bytes']!=size or
        type(attempt['timeout']) is not int or not 900<=attempt['timeout']<=1800 or
        attempt['max_credit_usd']!=credit_cap):
        raise ValueError('preparation attempt identity differs')
    from decimal import Decimal, InvalidOperation
    try:
        ceiling=Decimal(attempt['compute_ceiling_usd'])
    except (InvalidOperation,TypeError,ValueError):
        raise ValueError('invalid compute ceiling') from None
    if not isinstance(attempt['compute_ceiling_usd'],str) or not ceiling.is_finite() or not 0<ceiling<=Decimal('1.5'):
        raise ValueError('invalid compute ceiling')
    if (result!={'generation':generation,'identity':ident,'manifest_sha256':seal,
                 'verified_bytes':size,'source_restore_verified':False}|result_extra or
        type(result.get('verified_bytes')) is not int or result.get('source_restore_verified') is not False):
        raise ValueError('completed preparation receipt differs')
    return True


def restore_controller(store,generation,ident,seal,root_input,hostroot,lower,image,
                       backing,candidate,deps,donor,limits,seconds,lfs,git,*,receipt_evidence=None,compact_capacity=None):
    """Fresh disposable restore from independently read persistent chunks.

    The store must be an independent provider reader, not the local publish
    mount cache. The caller establishes and preserves exact lower image
    identity and the external hard deadline. No compile admission.
    """
    from modal_changed_layer import recover
    identity(ident)
    limits.validate()
    compact=generation.startswith('layer-compact-')
    logical=limits.expanded
    if (ident.get('phase')!='source-prepared' or
        ident['kernel_sha256']!=KERNEL_SHA or
        (not compact and limits.payload!=logical) or
        (compact and not 0<limits.payload<logical) or
        type(seconds) is not int or not 0<seconds<=limits.restore_seconds or seconds>1800 or
        candidate!=CANDIDATE or os.geteuid()!=0):
        raise ValueError('invalid restored preparation admission')
    deadline=monotonic()+seconds
    nonoverlap(root_input,hostroot,lower,image,backing,candidate,deps,donor)
    verify_immutable_inputs(root_input,lower,deps,donor)
    verify_recovery_receipts(generation,ident,seal,logical,receipt_evidence,
                             compact_cap=limits.payload if compact else None)
    if compact:
        from modal_compact_topology import CompactCapacity, ScopedReadStore
        if (type(compact_capacity) is not CompactCapacity or
            compact_capacity.encoded_cap!=limits.payload or
            not isinstance(store,ScopedReadStore) or store.root!=prefix(generation)):
            raise ValueError('compact recovery requires scoped reader and aggregate reservation')
        compact_capacity.validate()
        nonoverlap(store.mount,root_input,hostroot,lower,image,backing,candidate,deps,donor)
    elif compact_capacity is not None:
        raise ValueError('compact capacity on legacy recovery')
    if inspect_mount(deps)!=BASELINE:
        raise ValueError('restored dependency baseline mismatch')
    if not mounted(lower) or not os.statvfs(lower).f_flag & os.ST_RDONLY:
        raise ValueError('restored original lower not read-only')
    fs=os.statvfs(image.parent)
    if fs.f_bavail*fs.f_frsize<logical+84*GIB:
        raise ValueError('restore layer plus existing guest reserve unavailable')
    # Verify every chunk and whole image digest BEFORE exposing it as a mount.
    if compact:
        from modal_compact_layer import recover as recover_compact
        expected_count=json.loads(receipt_evidence['result'])['encoded_bytes']
        recover_compact(store,generation,ident,seal,image,logical,limits.payload,deadline,
                        expected_count=expected_count)
    else:
        recover(store,generation,ident,seal,image,logical,deadline)
    attach(lower,image,backing,candidate,logical,deadline,fresh=False)
    companions=real_directory(backing/'companions')
    try:
        check_prepared(candidate.parent,phase='source-prepared')
        expected={'schema':1,'pins':PINS,'dependency_seal':SEAL,'root_seal':ROOT_SEAL,
                  'kernel_archive_sha256':KERNEL_SHA,
                  'host_package_state_sha256':ident['toolchain_sha256']}
        if json.loads(read_bounded_file(companions/RECEIPT,4096))!=expected:
            raise ValueError('persistent layer companion receipt mismatch')
        stage(root_input,hostroot,max(1,int(remaining(deadline))),published_seal=ROOT_SEAL)
        verify_immutable_inputs(root_input,lower,deps,donor)
        run_isolated(hostroot,candidate,companions,deps,donor,deadline,lfs,git,verify=True)
    finally:
        detach(backing,candidate,image,logical,deadline)
    remaining(deadline)
    print('ACTUAL_PERSISTENT_CHANGED_LAYER_ORIGINAL_RESTORE_VERIFIED; NO_COMPILE_ADMISSION',flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--child',action='store_true')
    p.add_argument('--inside',action='store_true')
    p.add_argument('--verify-child',action='store_true')
    p.add_argument('--verify-inside',action='store_true')
    for name in ('hostroot','candidate','companions','deps','donor','tools'):
        p.add_argument('--'+name,type=Path)
    p.add_argument('--seconds',type=int,required=True)
    p.add_argument('--max-lfs-bytes',type=int,required=True)
    p.add_argument('--max-git-bytes',type=int,required=True)
    a=p.parse_args()
    if a.child and not (a.inside or a.verify_inside) and all(x is not None for x in (a.hostroot,a.candidate,a.companions,a.deps,a.donor,a.tools)):
        child_setup(a.hostroot,a.candidate,a.companions,a.deps,a.donor,a.tools,a.seconds,a.max_lfs_bytes,a.max_git_bytes,verify=a.verify_child)
    elif (a.inside != a.verify_inside) and not (a.child or a.verify_child):
        inside(a.seconds,a.max_lfs_bytes,a.max_git_bytes,verify=a.verify_inside)
    else:
        p.error('guest internal entry only; external reviewed controller required')
