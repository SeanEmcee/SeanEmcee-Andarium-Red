"""Source-owned offline adapter for the exact protected Red producer.

Derive directly from the reviewed editable source, never a previous derivative.
Only the network transport is replaced. Run the original kernel checks,
overlay, AOSP patch application, original final verifiers and source marker.
No provider API, allocation, full copy, compile or automatic activation.
The caller must establish an exclusive disposable candidate, verified local
inputs, actual provider network block, storage reservation and hard timeout.
"""
import argparse
import hashlib
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
from time import monotonic

from modal_offline_repo import Guard, check_git_root, real_directory, offline_sync
from modal_auxiliary_pack import deliver

RED='9c8ef6179fc2eac39b206f6afdd2beff350aa999'
PRODUCER_BLOB='a32e36e1f7cc2a4757c73412c15ea391231c97bc'
REL='scripts/build_red_android17_proof.sh'
# Exact retained Repo candidate independently qualified by 47439002945.
# The old pin remains immutable in the consumed authorization's source.
REPO='d7c431b9968d928373fe9b463a51d304d3b2c48a'
REPO_TREE='ef07fad6abcb54fef7e459f24031d8ce7bc64081'
AOSP=Path('/work/aosp17')
KERNARIUM='fbe12ee72d195f0241c4fc24090a98b259026604'

def check_repo_control(guard,aosp):
    """Require the exact independently qualified retained control identity.

    No fallback revision, source replacement or network fetch. Used for the
    mounted original, disposable producer and independent recovered source.
    """
    from modal_offline_repo import verify_manifest_entry, MANIFEST_COMMIT, MANIFEST_TREE
    control=real_directory(aosp/'.repo')
    code=real_directory(control/'repo')
    manifests=real_directory(control/'manifests')
    check_git_root(guard,code,control,REPO,REPO_TREE)
    check_git_root(guard,manifests,control,MANIFEST_COMMIT,MANIFEST_TREE)
    verify_manifest_entry(guard,control,manifests)
    launcher=code/'repo'
    if launcher.is_symlink() or not launcher.is_file() or launcher.resolve(strict=True)!=launcher:
        raise ValueError('exact qualified Repo launcher missing')
    print('QUALIFIED_REPO_CONTROL_IDENTITY_PASS revision='+REPO+' tree='+REPO_TREE,flush=True)
    return launcher


def once(text,anchor):
    if text.count(anchor)!=1:
        raise ValueError('original producer anchor drift: '+anchor[:80])
    return text.index(anchor)


def derive(red, helper):
    """Return one reviewed transport derivative of pristine pinned source."""
    guard=Guard(120,1)
    real_directory(red)
    # Verify only tracked state and original blob before generation. The
    # caller also checks full clean source before running any derivative.
    check_git_root(guard,red,red,RED)
    original=red/REL
    if original.is_symlink() or not original.is_file():
        raise ValueError('missing original editable producer')
    raw=guard.git(red,'cat-file','blob','HEAD:'+REL)
    blob=hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()
    if blob!=PRODUCER_BLOB or original.read_bytes()!=raw:
        raise ValueError('original producer blob drift')
    script=raw.decode('utf-8')
    # Preserve original kernel and tool checks before preparing any input.
    checkpoint_anchor='# A split build must use the same reviewed source and variant in both phases.'
    at=once(script,checkpoint_anchor)
    helper_arg=shlex.quote(str(helper))
    gate=(
        '# Offline readiness transport: original kernel checks already passed.\n'
        'if (( ! source_checkpoint_only || use_prepared_source || ! diagnostic )) || [[ "$number" != 1001 ]]; then\n'
        '  echo "ERROR: offline adapter permits only reviewed source-only userdebug build 1001" >&2; exit 1\n'
        'fi\n'
        'python3 -B '+helper_arg+' --prepare-inputs --aosp "$aosp" --kernarium "$kernarium" '
        '--seconds "$ANDARIUM_OFFLINE_INPUT_SECONDS" --max-lfs-bytes "$ANDARIUM_OFFLINE_LFS_BYTES" '
        '--aux-archive "$ANDARIUM_OFFLINE_AUX_ARCHIVE" --aux-seal "$ANDARIUM_OFFLINE_AUX_SEAL" '
        '--aux-bytes "$ANDARIUM_OFFLINE_AUX_BYTES" --lfs-payloads "$ANDARIUM_OFFLINE_LFS_PAYLOADS" --lfs-source-layout "$ANDARIUM_OFFLINE_LFS_SOURCE_LAYOUT" --max-git-bytes "$ANDARIUM_OFFLINE_GIT_BYTES"\n\n')
    script=script[:at]+gate+script[at:]
    # The transport helper has executed real local synchronization, LFS and
    # original preflight before the overlay. Preserve the post-overlay
    # original preflight too, because the overlay changes vendor metadata.
    # Replace only original network init/cache/derived-sync region.
    start=once(script,"# The vendor's preparer requires an initialized Repo workspace; initialize")
    end=once(script,'  android/lineage-24/build/apply-aosp-patches.sh --aosp-source "$aosp"')
    if end<=start:
        raise ValueError('original transport anchor ordering drift')
    script=script[:start]+(
        '# Offline input delivery and local-only sync already completed above.\n'
        '# Never initialize or fetch from the network after the overlay.\n'
        'cd "$kernarium"\n'
        'if (( ! use_prepared_source )); then\n'
        '  android/lineage-24/build/preflight.sh --aosp-source "$aosp" --source-only\n'
    )+script[end:]
    # Fail closed even if someone changes arguments or future flow: omit
    # compiler branch entirely, retaining exact original source-only exit.
    boundary=once(script,'\nvariant=user\n')
    script=script[:boundary]+'\necho "ERROR: offline source producer reached compilation boundary" >&2\nexit 1\n'
    # The removed optional cache path had its own duplicate accessibility
    # verification. Require exact unmodified final verifier/marker block,
    # rather than comparing its count against that obsolete online cache.
    pristine=raw.decode('utf-8')
    final_anchor='  android/lineage-24/build/apply-aosp-patches.sh --aosp-source "$aosp"'
    final_block=pristine[once(pristine,final_anchor):once(pristine,'\nvariant=user\n')]
    if script.count(final_block)!=1:
        raise ValueError('original patch, verifier or checkpoint block changed')
    for token in ('verify-kernel-artifact.py','integrate_andarium.py'):
        if script.count(token)!=pristine.split('\nvariant=user\n',1)[0].count(token):
            raise ValueError('original input or overlay checks changed: '+token)
    if 'repo init -u' in script or 'create_verified_repo_sync_driver.py' in script:
        raise ValueError('online transport remains in derivative')
    return script


def derive_restored_verifier(red,guard):
    """Exact original prepared-source branch; cut before compilation."""
    real_directory(red)
    rows=guard.git(red,'rev-parse','--path-format=absolute','--show-toplevel',
                   '--absolute-git-dir','--git-common-dir','HEAD','HEAD^{tree}').decode().splitlines()
    if (len(rows)!=5 or Path(rows[0]).resolve(strict=True)!=red or
        any(not Path(p).resolve(strict=True).is_relative_to(red) for p in rows[1:3]) or
        rows[3]!=RED or rows[4]!='5184e035443a9f51e3b192e10a35d668710e2c32' or
        guard.git(red,'status','--porcelain','--untracked-files=no')):
        raise ValueError('restored producer tracked source identity mismatch')
    original=red/REL
    raw=guard.git(red,'cat-file','blob','HEAD:'+REL)
    blob=hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()
    if (blob!=PRODUCER_BLOB or original.is_symlink() or
        not original.is_file() or original.read_bytes()!=raw):
        raise ValueError('original restored-source verifier blob drift')
    pristine=raw.decode('utf-8')
    boundary=once(pristine,'\nvariant=user\n')
    # Preserve every original preflight and final verifier. The strict
    # mode check precedes the original overlay/init/sync decision.
    anchor='# A split build must use the same reviewed source and variant in both phases.'
    at=once(pristine,anchor)
    mode_gate=(
        'if (( ! use_prepared_source || source_checkpoint_only || ! diagnostic )) || [[ "$number" != 1001 ]]; then\n'
        '  echo "ERROR: restored verifier requires exact prepared userdebug build 1001" >&2; exit 1\n'
        'fi\n')
    return pristine[:at]+mode_gate+pristine[at:boundary]+(
        '\necho "ORIGINAL_RESTORED_SOURCE_VERIFIERS_PASS; NO_COMPILATION"\nexit 0\n')


def verify_restored_source(red,kernarium,aosp,kernel,proof,seconds,max_lfs_bytes):
    """Run original prepared marker, kernel, final routes/device and auxiliary verifiers.

    The restored ext4 image is a disposable private copy. The controller
    independently authenticates the complete persisted image before mount.
    """
    from modal_checkpoint_stage import check_prepared
    from modal_offline_repo import (verify_lfs, manifest_map, verify_manifest_entry,
                                    MANIFEST_COMMIT, MANIFEST_TREE)
    from modal_restored_base_verify import verify_projects
    guard=Guard(seconds,max_lfs_bytes)
    if aosp!=AOSP or not all(p.is_absolute() for p in (red,kernarium,kernel,proof)):
        raise ValueError('exact restored source layout required')
    check_prepared(aosp.parent,phase='source-prepared')
    # Kernarium is intentionally modified by the original Red integration.
    # Its base HEAD and Git directory must match, not a false clean-tree gate.
    real_directory(kernarium)
    rows=guard.git(kernarium,'rev-parse','--path-format=absolute','--show-toplevel',
                   '--absolute-git-dir','--git-common-dir','HEAD','HEAD^{tree}').decode().splitlines()
    if (len(rows)!=5 or Path(rows[0]).resolve(strict=True)!=kernarium or
        any(not Path(p).resolve(strict=True).is_relative_to(kernarium) for p in rows[1:3]) or
        rows[3]!=KERNARIUM or rows[4]!='4bbe785cc473594874a0067b6281aa7c9d81f179'):
        raise ValueError('restored Kernarium base identity differs')
    launcher=check_repo_control(guard,aosp)
    code=launcher.parent
    derivative=derive_restored_verifier(red,guard)
    original=red/REL
    original_hash=hashlib.sha256(original.read_bytes()).hexdigest()
    with tempfile.NamedTemporaryFile(mode='w',prefix='.andarium-restored-verifier-',
                                     suffix='.sh',dir=original.parent,delete=False) as f:
        f.write(derivative)
        script=Path(f.name)
    try:
        guard.run(red,'bash','-n',str(script))
        env=guard.env.copy()
        env.pop('ANDARIUM_ACCESSIBILITY_CACHE',None)
        env.update(PATH=str(code)+os.pathsep+os.environ.get('PATH',''))
        subprocess.run(['bash',str(script),str(kernarium),str(aosp),str(kernel),str(proof),
                        '1001','--jobs','4','--diagnostic-userdebug','--use-prepared-source'],
                       cwd=red,env=env,stdin=subprocess.DEVNULL,check=True,timeout=guard.remaining())
    finally:
        script.unlink()
        if hashlib.sha256(original.read_bytes()).hexdigest()!=original_hash:
            raise ValueError('original producer changed during verification')
    # Original final verifier proves base pins and routed patch identities.
    # Independently confine every resolved project Git root and verify actual
    # LFS materialization, including original project object storage.
    current=manifest_map(guard.run(aosp,sys.executable,'-B',str(launcher),'manifest','-r'))
    if len(current)!=1239:
        raise ValueError('restored final manifest count differs')
    if verify_projects(aosp,current,timeout=guard.remaining())!=1239:
        raise ValueError('restored project identity count differs')
    for path in current:
        verify_lfs(guard,aosp/path,materialize=False,boundary=aosp)
    check_prepared(aosp.parent,phase='source-prepared')
    guard.remaining()
    print('ORIGINAL_RESTORED_SOURCE_AND_LFS_PASS projects=1239 files='+str(guard.files)+
          ' bytes='+str(guard.bytes)+'; NO_COMPILATION',flush=True)


def prepare_inputs(aosp,kernarium,archive,seal,size,seconds,max_lfs_bytes,payload_root,source_layout,max_git_bytes):
    if aosp!=AOSP:
        raise ValueError('candidate must retain the reviewed absolute source path')
    guard=Guard(seconds,max_lfs_bytes)
    real_directory(aosp)
    real_directory(kernarium)
    check_git_root(guard,kernarium,kernarium,KERNARIUM)
    check_repo_control(guard,aosp)
    # New dependencies are installed only into the exclusive disposable tree.
    # Refuse partial or existing auxiliary checkouts; verify existing complete
    # inputs separately, rather than overwrite them or fetch replacements.
    roots=[aosp/'external'/x for x in ('mesa3d-venus','talkback','espeak-ng')]
    present=[x.exists() or x.is_symlink() for x in roots]
    if any(present) and not all(present):
        raise ValueError('partial auxiliary checkout set')
    if not any(present):
        deliver(archive,aosp,kernarium,seal,size,max(1,int(guard.remaining())))
    else:
        for path in roots:
            real_directory(path)
        for script in ('verify-mesa-venus-source.py','verify-accessibility-source.py'):
            guard.run(kernarium,sys.executable,'-B',str(kernarium/'android/lineage-24/tools'/script),
                      '--android-root',str(kernarium/'android/lineage-24'),'--aosp-source',str(aosp))
    offline_sync(aosp,kernarium,REPO,REPO_TREE,max(1,int(guard.remaining())),max_lfs_bytes,payload_root=payload_root,source_layout=source_layout,max_git_bytes=max_git_bytes)


def execute(red,kernarium,aosp,kernel,proof,archive,seal,size,seconds,max_lfs_bytes,payload_root,source_layout,max_git_bytes,*,derive_only=False):
    guard=Guard(seconds,max_lfs_bytes)
    helper=Path(__file__).resolve(strict=True)
    text=derive(red,helper)
    original=red/REL
    original_hash=hashlib.sha256(original.read_bytes()).hexdigest()
    print('OFFLINE_ORIGINAL_PRODUCER_BLOB='+PRODUCER_BLOB,flush=True)
    print('OFFLINE_DERIVED_PRODUCER_SHA256='+hashlib.sha256(text.encode()).hexdigest(),flush=True)
    print('OFFLINE_INPUT_HELPER_SHA256='+hashlib.sha256(helper.read_bytes()).hexdigest(),flush=True)
    with tempfile.NamedTemporaryFile(mode='w',prefix='.andarium-offline-',suffix='.sh',
                                     dir=original.parent,delete=False) as f:
        f.write(text)
        derivative=Path(f.name)
    try:
        guard.run(red,'bash','-n',str(derivative))
        if derive_only:
            print('ACTUAL_PINNED_PRODUCER_DERIVATION_AND_SYNTAX_PASS; NO_SOURCE_PREPARATION',flush=True)
            return
        if aosp!=AOSP or not all(x is not None and x.is_absolute() for x in (kernarium,kernel,proof,archive,payload_root)):
            raise ValueError('explicit reviewed absolute candidate and input paths required')
        if not isinstance(seal,str) or len(seal)!=64 or any(c not in '0123456789abcdef' for c in seal) or type(size) is not int or size<=0:
            raise ValueError('independent auxiliary archive receipt required')
        if proof.exists() or proof.is_symlink():
            raise ValueError('existing proof output')
        # Original producer's Repo command is always the actual pinned
        # installed launcher, not a stub or permissive command interceptor.
        launcher=check_repo_control(guard,aosp)
        # Original Git identity preflight retained: private temporary Git
        # config supplies the required noninteractive identity, not user state.
        with tempfile.TemporaryDirectory(prefix='.andarium-offline-config-') as tmp:
            cfg=Path(tmp)/'gitconfig'
            cfg.write_text('[user]\n name = Andarium offline producer\n email = andarium@localhost.invalid\n')
            cfg.chmod(0o600)
            env=guard.env.copy()
            env.update(GIT_CONFIG_GLOBAL=str(cfg),GIT_AUTHOR_NAME='Andarium offline producer',
                       GIT_AUTHOR_EMAIL='andarium@localhost.invalid',GIT_COMMITTER_NAME='Andarium offline producer',
                       GIT_COMMITTER_EMAIL='andarium@localhost.invalid',
                       PATH=str(launcher.parent)+os.pathsep+os.environ.get('PATH',''),
                       ANDARIUM_OFFLINE_INPUT_SECONDS=str(max(1,int(guard.remaining()))),
                       ANDARIUM_OFFLINE_LFS_BYTES=str(max_lfs_bytes),
                       ANDARIUM_OFFLINE_LFS_PAYLOADS=str(payload_root),
                       ANDARIUM_OFFLINE_LFS_SOURCE_LAYOUT=source_layout,
                       ANDARIUM_OFFLINE_GIT_BYTES=str(max_git_bytes),
                       ANDARIUM_OFFLINE_AUX_ARCHIVE=str(archive),ANDARIUM_OFFLINE_AUX_SEAL=seal,
                       ANDARIUM_OFFLINE_AUX_BYTES=str(size))
            env.pop('ANDARIUM_ACCESSIBILITY_CACHE',None)
            subprocess.run(['bash',str(derivative),str(kernarium),str(aosp),str(kernel),str(proof),
                            '1001','--jobs','4','--diagnostic-userdebug','--source-checkpoint-only'],
                           cwd=red,env=env,stdin=subprocess.DEVNULL,check=True,timeout=guard.remaining())
            guard.remaining()
        # Original producer, not this adapter, creates the source marker.
        from modal_checkpoint_stage import check_prepared
        check_prepared(aosp.parent,phase='source-prepared')
        print('ORIGINAL_OFFLINE_SOURCE_PRODUCER_COMPLETED; PERSISTENCE_SEPARATE',flush=True)
    finally:
        derivative.unlink()
        if hashlib.sha256(original.read_bytes()).hexdigest()!=original_hash:
            raise ValueError('original producer changed')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--derive-only',action='store_true')
    p.add_argument('--prepare-inputs',action='store_true')
    p.add_argument('--red',type=Path)
    p.add_argument('--aosp',type=Path)
    p.add_argument('--kernarium',type=Path)
    p.add_argument('--kernel',type=Path)
    p.add_argument('--proof',type=Path)
    p.add_argument('--aux-archive',type=Path)
    p.add_argument('--aux-seal')
    p.add_argument('--aux-bytes',type=int)
    p.add_argument('--lfs-payloads',type=Path)
    p.add_argument('--lfs-source-layout',choices=('sealed','retained-worktree'),default='sealed')
    p.add_argument('--seconds',type=int,required=True)
    p.add_argument('--max-lfs-bytes',type=int,required=True)
    p.add_argument('--max-git-bytes',type=int,default=0)
    a=p.parse_args()
    if a.prepare_inputs and not a.derive_only and all(x is not None for x in (a.aosp,a.kernarium,a.aux_archive,a.aux_seal,a.aux_bytes,a.lfs_payloads)) and not any((a.red,a.kernel,a.proof)):
        prepare_inputs(a.aosp,a.kernarium,a.aux_archive,a.aux_seal,a.aux_bytes,a.seconds,a.max_lfs_bytes,a.lfs_payloads,a.lfs_source_layout,a.max_git_bytes)
    elif not a.prepare_inputs and a.red is not None:
        execute(a.red,a.kernarium,a.aosp,a.kernel,a.proof,a.aux_archive,a.aux_seal,a.aux_bytes,a.seconds,a.max_lfs_bytes,a.lfs_payloads,a.lfs_source_layout,a.max_git_bytes,derive_only=a.derive_only)
    else:
        p.error('explicit original source checkout or internal input preparation required')
