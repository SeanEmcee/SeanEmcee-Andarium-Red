"""Offline V5 compiler for an already admitted disposable guest only.

No provider client, credential, publication, allocation or budget release.
The outer controller owns the shorter absolute deadline, kill and cleanup.
Never use the previous compact-attempt entry point for compilation.
"""
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile
from time import monotonic

import modal_isolated_prepare as prep
from modal_changed_layer import (attach, detach, hash_image, remaining, mounted,
                                 real_directory, nonoverlap, GIB)
from modal_offline_producer import derive_restored_verifier, check_repo_control, once, REL
from modal_offline_repo import Guard, build_tools_input
from modal_prepare_guest import BACKING, CANDIDATE, IMAGE, LOWER, SIZE, LFS, GIT

VENDOR = Path("android/lineage-24/build/build-aosp.sh")
VENDOR_SHA = "ae50320d6d87e3f2aa42945befe07daf38776b26613fa20ce92b92b8ce25893b"
ORIGINAL_SHA = "21ebecd726c3c7e37550fbeabfc63047e2d6fb2772956c5e72e45726ad7af70d"
SCRATCH = Path("/andarium-build")
ROOT = Path("/andarium-build-root")
PRODUCT = Path("/work/build-output")
TARGET = Path("andarium-red-userdebug/target/product/lineage_andarium/obj/"
              "PACKAGING/target_files_intermediates/lineage_andarium-target_files.zip")
MAX_SECONDS = 19260  # 19800 minus host, command and proof reserves


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def pinned_commit_type(git, path, name, revision, deadline):
    """Check a cold image read once, within the enclosing verification deadline."""
    limit = 120
    if deadline is not None:
        limit = min(300 if path == LOWER / name else 120, remaining(deadline))
    try:
        return git(path, 'cat-file', '-t', revision, timeout=limit)
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError, OSError) as exc:
        if isinstance(exc, subprocess.TimeoutExpired):
            reason = 'TIMEOUT'
        elif isinstance(exc, subprocess.CalledProcessError):
            reason = 'EXIT'
        else:
            reason = 'OSERROR'
        print('V5_COMMIT_READ', reason, hashlib.sha256(os.fsencode(name)).hexdigest(),
              flush=True)
        raise


RUST_PROJECT = Path('external/rust/android-crates-io')
RUST_DB = 'crates/android_bp/src/test_db.tar.xz'
RUST_REV = '1f5e95cd6e996995023c9c0f7df0f15a8a43269e'
RUST_TREE = '2be2b1ac05d90931df14fec03dd1f404a130335f'
RUST_BLOB = '6cd15751549f23c20f7c6be31be3cf00a4d9aafe'
RUST_OID = 'faa09385f32d8b3e4518c14384b52ef94f6430da5a838307a2e0af2940b89608'


def verify_rust_db(guard, project):
    """Android vendors the pointer bytes as an ordinary, checksummed crate file.

    Git LFS lists this blob by content even though Android assigns no filter.
    Verify it on both discovery and restored-source checks, without smudging.
    """
    from modal_offline_repo import read_bounded_file
    guard.remaining()
    def git(*args):
        return guard.git(project, *args, cap=1024)

    require(git('rev-parse', 'HEAD', 'HEAD^{tree}').splitlines() ==
            [RUST_REV.encode(), RUST_TREE.encode()], 'Rust project revision differs')
    require(git('ls-tree', 'HEAD', '--', RUST_DB) ==
            f'100644 blob {RUST_BLOB}\t{RUST_DB}\n'.encode(), 'Rust database blob differs')
    require(git('ls-files', '--stage', '--', RUST_DB) ==
            f'100644 {RUST_BLOB} 0\t{RUST_DB}\n'.encode(), 'Rust database index differs')
    for flags in (('--cached',), ()):
        require(git('check-attr', *flags, '-z', 'filter', '--', RUST_DB) ==
                RUST_DB.encode() + b'\0filter\0unspecified\0', 'Rust database filter differs')
    data = git('cat-file', 'blob', 'HEAD:' + RUST_DB)
    # crates/android_bp/.cargo-checksum.json pins these 132 bytes.
    require(len(data) == 132 and hashlib.sha256(data).hexdigest() ==
            'c15ed7810e0ca86946f20849b8d426b7cf2f8f838b70dde07f430a7cd729f667',
            'Rust database checksum differs')
    path = project / RUST_DB
    require(path.resolve(strict=True) == path and read_bounded_file(path, len(data)) == data,
            'Rust database worktree differs')
    guard.remaining()


@contextmanager
def retained_lfs_input(guard, root, project, name, oid, size):
    """Select one retained source using only the verified HEAD pointer.

    Repo stores media separately from the checkout. Never follow donor Git
    config or invoke Git on the donor. Only absence permits worktree use.
    The caller streams once into a private temp, verifies and links it.
    """
    guard.remaining()
    require(root.is_absolute() and os.statvfs(root).f_flag & os.ST_RDONLY,
            'retained source donor must be a read-only filesystem')
    require(project.parts and not project.is_absolute() and '..' not in project.parts
            and name and not Path(name).is_absolute() and '..' not in Path(name).parts
            and len(oid) == 64 and all(c in '0123456789abcdef' for c in oid),
            'invalid retained media key')
    media = (Path('.repo/projects') / (str(project) + '.git') /
             'lfs/objects' / oid[:2] / oid[2:4] / oid)
    kind = 'MEDIA'
    observed = 'UNKNOWN'
    try:
        for kind, relative in (('MEDIA', media), ('WORKTREE', project / name)):
            path = root
            try:
                for part in relative.parts:
                    guard.remaining()
                    path /= part
                    info = path.lstat()
                    require(not stat.S_ISLNK(info.st_mode), 'redirected retained LFS source')
            except FileNotFoundError:
                if kind == 'MEDIA':
                    continue
                observed = 'ABSENT'
                raise
            observed = str(info.st_size) if stat.S_ISREG(info.st_mode) else 'NONFILE'
            require(stat.S_ISREG(info.st_mode) and info.st_size == size,
                    'LFS object size or type mismatch')
            require(os.statvfs(path).f_flag & os.ST_RDONLY, 'writable retained LFS input')
            guard.remaining()
            yield path
            return
    except Exception:
        # Only bounded identifiers leave the private log, never payload or path.
        print('V5_LFS_PROJECT', hashlib.sha256(os.fsencode(project)).hexdigest(), flush=True)
        print('V5_LFS_PATH', hashlib.sha256(os.fsencode(project / name)).hexdigest(), flush=True)
        print('V5_LFS_OID', oid, flush=True)
        print('V5_LFS_INPUT', kind, size, observed, flush=True)
        raise


def pinned(path, digest):
    require(path.is_file() and path.resolve(strict=True) == path and not path.is_symlink(),
            "missing or redirected producer")
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == digest, "producer hash differs")
    return raw.decode("utf-8")


SOONG_REV = 'a528a88bd553d2a449ad9338a3e944b89a164971'
SOONG_MAIN = 'fa57972b284800393e78b9b452604c28576350e63ce0d8f3dd1fd93b66fb9faf'
SOONG_DRIVER = '41361ba5badbe96adfb4f575b5b524bb1988dcacc8d40bbd43b51efd437fb9c1'
SOONG_POLICY = '3873978ec197ad8ace72888d61c5634dc879a891cf70ce964edfd944a44f1f21'


def host_policy(red):
    """Blueprint clears the environment before executing soong_build.

    Reuse the pinned producer's host-only adapter, changing only its Go
    settings for this VM. Keep its source checks even under python -O.
    """
    pinned(red / 'scripts/create_verified_soong_build_driver.py', SOONG_DRIVER)
    source = pinned(red / 'scripts/patch_soong_host_runtime.py', SOONG_POLICY)
    for old, new in (
            ('def main():', 'def main():\n    if not __debug__: raise RuntimeError("requires assertions")'),
            ('    clean_text = original.decode',
             '    assert git(repo, "rev-parse", "HEAD").stdout.strip() == ' + repr(SOONG_REV.encode()) +
             '\n    assert hashlib.sha256(original).hexdigest() == ' + repr(SOONG_MAIN) +
             '\n    assert file.resolve(strict=True) == file and file.stat().st_nlink == 1' +
             '\n    clean_text = original.decode'),
            ('debug.SetMemoryLimit(6 *', 'debug.SetMemoryLimit(32 *'),
            ('runtime.GOMAXPROCS(1)', 'runtime.GOMAXPROCS(21)'),
            ('GoLimit=6GiB GOGC=20 GOMAXPROCS=1', 'GoLimit=32GiB GOGC=20 GOMAXPROCS=21'),
            ('Go 6GiB, GC 20%, GOMAXPROCS=1', 'Go 32GiB, GC 20%, GOMAXPROCS=21')):
        once(source, old)
        source = source.replace(old, new)
    compile(source, '<host-policy>', 'exec')
    return source


def oom_kills():
    # VM-wide evidence only. A positive delta cannot identify a specific victim.
    try:
        with open('/proc/vmstat') as stream:
            for line in stream:
                if line.startswith('oom_kill '):
                    return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return None


@contextmanager
def compiler_metrics():
    import resource
    before = oom_kills()
    try:
        yield
    finally:
        after = oom_kills()
        delta = after - before if None not in (before, after) and after >= before else 'UNKNOWN'
        peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
        print('V5_COMPILER_RESOURCES CHILD_MAXRSS_KIB', peak, 'VM_OOM_KILLS', delta, flush=True)


def derive(red, kernarium, guard):
    # The restored verifier authenticates the original commit, tree, tracked
    # state and blob, then enforces prepared, diagnostic, build 1001 only.
    checked = derive_restored_verifier(red, guard)
    checked = checked[:once(checked, '\necho "ORIGINAL_RESTORED_SOURCE_VERIFIERS_PASS; NO_COMPILATION"')]
    original = pinned(red / REL, ORIGINAL_SHA)
    vendor = kernarium / VENDOR
    pinned(vendor, VENDOR_SHA)
    require(os.access(vendor, os.X_OK), "vendor build script is not executable")
    guard.run(kernarium, 'bash', '-n', str(vendor))
    # Remove unreachable online initialization, overlay and sync branches.
    start = once(checked, '\nelse\n  # Non-idempotent overlay installation')
    stop = once(checked, 'python3 -B android/lineage-24/tools/verify-aosp-patches.py')
    require(start < stop, "verifier ordering")
    checked = checked[:start] + '\nfi\ncd "$kernarium"\n' + checked[stop:]
    # Keep the original verified driver, including its exit trap and its
    # exact restore before the final vendor source checks.
    tail = original[once(original, '\nvariant=user\n'):]
    setting = 'export ANDARIUM_RED_MEMORY_PATCH_SCRIPT="$repo_source/scripts/patch_soong_host_runtime.py"'
    once(tail, setting)
    tail = tail.replace(setting, 'export ANDARIUM_RED_MEMORY_PATCH_SCRIPT="${ANDARIUM_V5_POLICY:?}"')
    host_policy(red)
    # Under pipefail, grep -q can close a long listing before unzip exits.
    # Read through EOF, preserving failures from either process.
    old = "grep -Eq '^SYSTEM/(system/)?(xbin|bin)/su$'"
    once(tail, old)
    script = checked + tail.replace(old, old.replace('-Eq', '-E') + ' >/dev/null')
    for token in ('repo init', 'repo sync', 'integrate_andarium.py', 'apply-aosp-patches.sh'):
        require(token not in script, 'unexpected preparation command')
    for token in ('ANDARIUM_PREPARED_SOURCE_CHECKPOINT_MATCHED', 'verify-aosp-patches.py',
                  'verify-mesa-venus-source.py', 'verify-accessibility-source.py',
                  'assemble-image.sh', 'create_unsigned_proof.py', 'verify_red_android17_guest.py'):
        once(script, token)
    return script


# A verified Git alternate supplies objects only. On an interrupted Repo
# checkout, provide the pinned working files on disposable root, outside the
# fixed changed layer. Original project data is never edited or removed.
DEVICE_TOOLS = Path('/andarium-build-tools-worktree')


def stage_worktree(guard, root, work):
    import stat
    import modal_offline_repo as repo
    project = real_directory(root/repo.V5_PATH)
    gd = real_directory(root/'.repo/projects'/(repo.V5_PATH+'.git'))
    require(not os.path.lexists(work) and not work.is_relative_to(root), 'occupied worktree')
    require(guard.git(project,'rev-parse','HEAD','HEAD^{tree}').decode().splitlines() ==
            [repo.V5_REV,repo.V5_TREE], 'unexpected revision')
    index = gd/'index'
    missing_index = not os.path.lexists(index)
    require(missing_index or (index.is_file() and not index.is_symlink()), 'unsafe index')
    require(not os.path.lexists(gd/'index.lock'), 'locked index')
    listing = guard.git(project,'ls-tree','-rz',repo.V5_REV)
    entries = [row.split(b'\t',1) for row in listing.split(b'\0') if row]
    require(len(entries)==7201 and all(h.split()[0] in (b'100644',b'100755',b'120000')
            and h.split()[1]==b'blob' for h,_ in entries), 'worktree pin')
    expected = b''.join(h.split()[0]+b' '+h.split()[2]+b' 0\t'+p+b'\0' for h,p in entries)

    def inspect(p, mode, oid):
        st = p.lstat()
        if mode==b'120000':
            require(stat.S_ISLNK(st.st_mode),'link type')
            data = os.readlink(os.fsencode(p))
        else:
            require(stat.S_ISREG(st.st_mode) and st.st_size<=64495908 and
                    bool(st.st_mode&0o111)==(mode==b'100755'),'file type or mode')
            data = p.read_bytes()
        h = hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0')
        h.update(data)
        require(h.hexdigest().encode()==oid,'existing or generated payload differs')
        return len(data)

    def compare_index():
        require(guard.git(project,'ls-files','--stage','-z')==expected and
                all(x.startswith(b'H ') for x in guard.git(project,'ls-files','-v','-z').split(b'\0') if x),
                'modified or hidden index entries')

    if not missing_index:
        compare_index()
        if not guard.git(project,'status','--porcelain','--untracked-files=normal'):
            print('V5_PROJECT_CHECKOUT_PRESENT',flush=True)
            return False
    # Generate only into a new private directory. A temporary index reads
    # exactly the authenticated tree even if Repo never made its own index.
    fs = os.statvfs(work.parent)
    require(fs.f_bavail*fs.f_frsize >= 2*GIB, 'insufficient checkout scratch')
    work.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(dir=work.parent) as tmp:
        alt = Guard(min(1800,int(guard.remaining())),1)
        alt.deadline = guard.deadline
        alt.env = guard.env | {'GIT_INDEX_FILE':str(Path(tmp)/'index')}
        alt.git(project,'-c','core.hooksPath=/dev/null','read-tree',repo.V5_REV)
        alt.git(project,'-c','core.hooksPath=/dev/null','checkout-index','--all','--prefix='+str(work)+'/')
        require(alt.git(project,'ls-files','--stage','-z')==expected, 'unexpected staged index')
        count = 0
        present = 0
        total = 0
        allowed = {'.git'}
        for header, name in entries:
            guard.remaining()
            rel = Path(os.fsdecode(name))
            require(not rel.is_absolute() and '..' not in rel.parts and '.git' not in rel.parts, 'path')
            allowed.add(str(rel))
            allowed.update(str(p) for p in rel.parents)
            path = work/rel
            mode, _, oid = header.split()
            total += inspect(path, mode, oid)
            count += 1
        require(count==7201 and total==1220807570, 'worktree length')
        # Reject all extra, redirected, modified and mode-changed entries,
        # including ignored files. Only genuinely absent files can be supplied.
        modes = {os.fsdecode(p):h.split() for h,p in entries}
        def fail(exc):
            raise exc
        for directory, dirs, files in os.walk(project,onerror=fail,followlinks=False):
            guard.remaining()
            for name in dirs+files:
                p = Path(directory)/name
                rel = str(p.relative_to(project))
                require(rel in allowed, 'unexpected retained entry')
                if rel=='.git':
                    require(p.is_symlink() or p.is_file(),'unexpected metadata')
                    continue
                if rel in modes:
                    mode, _, oid = modes[rel]
                    inspect(p, mode, oid)
                    present+=1
                else:
                    real_directory(p)
        if missing_index:
            # The candidate is a private overlay. Never replace an index.
            with (Path(tmp)/'index').open('rb') as src, index.open('xb') as dst:
                data = src.read(4*1024**2)
                require(0<len(data)<4*1024**2 and dst.write(data)==len(data),'index size')
    compare_index()
    (work/'.git').symlink_to(os.path.relpath(gd,project),target_is_directory=True)
    print('V5_PROJECT_CHECKOUT_VERIFIED',count,total,'MISSING',count-present,flush=True)
    return True


def tag_extension(base, effective):
    """Bind the exact pinned projects to commits even without local tag refs."""
    import xml.etree.ElementTree as ET
    from modal_existing_input_evidence import pins
    from modal_offline_repo import manifest_map
    expected = pins(base)
    require(set(manifest_map(effective)) == set(expected), 'manifest project set')
    def rows(raw):
        xml = ET.fromstring(raw)
        remotes = {r.get('name'):r.get('revision') for r in xml.findall('remote')}
        default = xml.find('default')
        result = {}
        for p in xml.iter('project'):
            name = p.get('name')
            path = p.get('path') or name
            remote = p.get('remote') or default.get('remote')
            rev = p.get('revision') or remotes[remote] or default.get('revision')
            files = tuple((f.tag,f.get('src'),f.get('dest')) for f in p)
            result[path] = ((name,remote,files),rev,p.get('upstream'))
        return result
    targets = rows(base)
    entries = rows(effective)
    xml = ET.Element('manifest')
    tags = {}
    for path, commit in sorted(expected.items()):
        identity, _, tag = targets[path]
        actual, rev, _ = entries[path]
        require(actual==identity, 'changed project identity or copy/link rule')
        if tag and tag.startswith('refs/tags/'):
            require(rev==tag, 'tag expression changed')
            tags[path] = (tag,commit)
            ET.SubElement(xml,'extend-project',{'name':identity[0],'path':path,
                'base-rev':tag,'revision':commit,'upstream':tag,'dest-branch':tag})
        else:
            require(rev==commit,'non-tag revision changed')
    require(len(tags)==950, 'unexpected tag count')
    return ET.tostring(xml,encoding='utf-8',xml_declaration=True)+b'\n',tags


def verify_local_tag(guard, project, tag, commit):
    """A missing name is permissible only for the verified pinned commit."""
    require(guard.git(project,'rev-parse','--verify','HEAD').strip()==commit.encode(),
            'worktree moved before local sync')
    with tempfile.TemporaryFile() as errors:
        result=subprocess.run(['git','show-ref','--verify','--quiet',tag],cwd=project,
                env=guard.env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                stderr=errors,timeout=guard.remaining())
        require(not errors.tell() and result.returncode in (0,1),'tag lookup failed')
    guard.remaining()
    if result.returncode==0:
        require(guard.git(project,'--no-replace-objects','rev-parse','--verify',
                          tag+'^{commit}').strip()==commit.encode(),'conflicting local tag')
        return True
    return False


@contextmanager
def pinned_tag_view(guard, aosp, base, repo):
    """Temporary Repo overlay only on the disposable source candidate."""
    from modal_existing_input_evidence import pins
    from modal_offline_repo import manifest_map
    before=repo('manifest')
    content,tags=tag_extension(base,before)
    present=0
    for path,(tag,commit) in tags.items():
        present+=verify_local_tag(guard,real_directory(aosp/path),tag,commit)
    print('V5_REPO_TAG_COUNTS',present,len(tags)-present,flush=True)
    with temporary_revisions(aosp,content):
        require(manifest_map(repo('manifest'))==pins(base),'effective sync revisions differ')
        yield
    require(repo('manifest')==before,'manifest rollback failed')


@contextmanager
def temporary_revisions(aosp, content):
    from modal_offline_repo import read_bounded_file, CAP
    local=real_directory(aosp/'.repo/local_manifests')
    original=local/'pin.xml'
    raw=read_bounded_file(original,CAP)
    require(set(local.iterdir())=={original},'unexpected manifest fragment')
    extra=local/'v5-offline-tags.xml'
    out=extra.open('xb')
    identity=os.fstat(out.fileno())
    complete=False
    try:
        with out:
            require(out.write(content)==len(content),'manifest write')
        complete=True
        require(read_bounded_file(extra,CAP)==content,'extension readback')
        yield
    finally:
        require(os.path.samestat(identity,extra.lstat()) and
                (not complete or read_bounded_file(extra,CAP)==content),
                'extension changed')
        extra.unlink()
        require(set(local.iterdir())=={original} and read_bounded_file(original,CAP)==raw,
                'manifest changed during sync')


def check_worktrees(guard, paths, inspect):
    """Keep up to 16 read-only checks busy, drain every reader before sync."""
    from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
    from itertools import islice
    entries = iter(paths)
    completed = 0
    guard.remaining()
    with ThreadPoolExecutor(max_workers=16) as pool:
        pending = {}
        while True:
            for path in islice(entries, 16-len(pending)):
                guard.remaining()
                pending[pool.submit(inspect, path)] = path
            if not pending:
                break
            done, _ = wait(pending, timeout=guard.remaining(), return_when=FIRST_COMPLETED)
            guard.remaining()
            if not done:
                raise TimeoutError('worktree deadline')
            for item in done:
                require(item.result()==pending.pop(item), 'unexpected status result')
                completed += 1
    guard.remaining()
    require(completed==len(paths), 'incomplete status review')


# The live rejection matched this exact manifest path and revision. Only
# inherited lock files in the untouched disposable view can be isolated.
GRPC_PATH = 'external/grpc-grpc'
GRPC_REV = 'a7112f326a9df61597d1bfdbdad7ad9ef3f764b7'
OPERATIONS = ('rebase-apply','rebase-merge','CHERRY_PICK_HEAD','MERGE_HEAD',
              'REVERT_HEAD','sequencer','BISECT_START','AUTO_MERGE')
LOCKS = ('index.lock','HEAD.lock')


def markers(work, gitdir):
    return tuple(name for name in OPERATIONS+LOCKS+('.dotest',)
                 if os.path.lexists((work if name=='.dotest' else gitdir)/name))


def show_markers(path, found):
    for name in found:
        print('V5_GIT_MARKER',hashlib.sha256(path.encode()).hexdigest(),
              name.upper().replace('-','_').replace('.','_'),flush=True)


def lock_record(path):
    import stat
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as f:
        st = os.fstat(f.fileno())
        require(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and st.st_size<=8*1024**2,
                'unsafe lock file')
        data = f.read(st.st_size+1)
        require(len(data)==st.st_size and os.path.samestat(path.lstat(),st)
                and os.fstat(f.fileno()).st_mtime_ns==st.st_mtime_ns, 'lock changed')
        return st.st_size,hashlib.sha256(data).hexdigest()


def verify_index(guard,root,path,revision):
    from modal_offline_repo import read_bounded_file
    work=real_directory(root/path)
    gd=real_directory(root/'.repo/projects'/(path+'.git'))
    pin=revision.encode('ascii')
    def git(*args):
        return guard.git(work,'--no-replace-objects','-c','core.hooksPath=/dev/null',*args)
    require(git('rev-parse','--path-format=absolute','--show-toplevel','--absolute-git-dir',
                '--git-common-dir','HEAD').splitlines()==[os.fsencode(work),os.fsencode(gd),
                os.fsencode(gd),pin] and read_bounded_file(gd/'HEAD',256)==pin+b'\n',
            'snapshot project identity')
    # Compare modes, object IDs, stage numbers and raw paths. Reject sparse
    # or hidden changes even when git status happens to report a clean tree.
    expected=bytearray()
    for record in git('ls-tree','-rz',revision).split(b'\0'):
        if not record:
            continue
        meta,filename=record.split(b'\t',1)
        mode,kind,oid=meta.split()
        require(kind in (b'blob',b'commit'), 'unrecognized tree object')
        expected.extend(mode+b' '+oid+b' 0\t'+filename+b'\0')
    require(expected and git('ls-files','--stage','-z')==expected and
            all(row.startswith(b'H ') for row in git('ls-files','-v','-z').split(b'\0') if row),
            'snapshot index differs')
    require(not git('status','--porcelain','--untracked-files=normal'), 'snapshot project dirty')
    return hashlib.sha256(read_bounded_file(gd/'index',8*1024**2)).digest()


def isolate_inherited_locks(guard,lower,candidate,backing,path,revision):
    """Private, single-writer overlay only, before any producer or Git writer."""
    from modal_changed_layer import (readonly_mount, mount_record, verify_overlay_options,
                                     overlay_defaults)
    from modal_compact_topology import reject_nested
    guard.remaining()
    require(path==GRPC_PATH and os.geteuid()==0, 'unexpected isolation scope')
    lower_id=readonly_mount(lower)
    upper=real_directory(backing/'upper')
    view=mount_record(candidate)
    require(view and view[1]==b'overlay' and not any(upper.iterdir()),'requires pristine overlay')
    verify_overlay_options(view[3],lower,upper,backing/'work',overlay_defaults())
    reject_nested(lower)
    reject_nested(candidate)
    relative=Path('.repo/projects')/(path+'.git')
    original=real_directory(lower/relative)
    effective=real_directory(candidate/relative)
    old=markers(real_directory(lower/path),original)
    current=markers(real_directory(candidate/path),effective)
    show_markers(path,current)
    require(old==current and set(old)<=set(LOCKS),'unresolved operation or new lock')
    if not old:
        return
    records={k:lock_record(original/k) for k in old}
    require(all(lock_record(effective/k)==records[k] for k in old),'lock provenance')
    index=verify_index(guard,lower,path,revision)
    require(verify_index(guard,candidate,path,revision)==index and not any(upper.iterdir()),
            'source or candidate changed before isolation')
    # A fresh private directory on the merged filesystem preserves lock bytes.
    # The original lock is still present through the protected lower mount.
    folder=real_directory(candidate/'.repo')/'v5-grpc-quarantine'
    require(not os.path.lexists(folder),'occupied quarantine')
    guard.remaining()
    folder.mkdir(mode=0o700)
    for k in old:
        target=folder/k
        require(not os.path.lexists(target) and lock_record(effective/k)==records[k]
                and not os.path.lexists(upper/relative/k), 'lock changed before isolation')
        (effective/k).rename(target)
        require(lock_record(target)==records[k] and lock_record(original/k)==records[k]
                and not os.path.lexists(effective/k),'quarantine verification')
    require(readonly_mount(lower)==lower_id and mount_record(candidate)==view
            and markers(lower/path,original)==old and not markers(candidate/path,effective)
            and verify_index(guard,candidate,path,revision)==index
            and verify_index(guard,lower,path,revision)==index,'lock isolation changed source')
    print('V5_INHERITED_LOCKS_ISOLATED',len(old),flush=True)



def verify_detached(guard, aosp, expected):
    """Reject attached, in-progress, redirected or moved project HEADs."""
    from modal_offline_repo import read_bounded_file
    def inspect(path):
        try:
            work = real_directory(aosp/path)
            gitdir = real_directory(aosp/'.repo/projects'/(path+'.git'))
            commit = expected[path].encode('ascii')
            require(read_bounded_file(gitdir/'HEAD', 256) == commit+b'\n',
                    'expected an already detached project')
            found = markers(work,gitdir)
            if found:
                show_markers(path,found)
                raise ValueError('unfinished Git operation')
            actual = guard.git(work,'rev-parse','--path-format=absolute',
                               '--show-toplevel','--absolute-git-dir','HEAD')
            require(actual.splitlines()==[os.fsencode(work),os.fsencode(gitdir),commit],
                    'pinned checkout or Git directory redirected')
        except Exception:
            print('V5_HEAD_REJECTED',hashlib.sha256(path.encode()).hexdigest(),flush=True)
            raise
        return path
    check_worktrees(guard,expected,inspect)


def sync_detached(guard, aosp, launcher, expected, *, only=None):
    """Repo --detach checks out even an identical detached HEAD. Prove it instead."""
    from modal_offline_repo import V5_PATH, V5_REV
    require(launcher==aosp/'.repo/repo/repo' and not launcher.is_symlink()
            and launcher.is_file(), 'unexpected launcher')
    if only is None:
        require(len(expected)==1239, 'incomplete sync')
        selected = expected
        args = ()
    else:
        # Isolated single-project test only. The guest has no selector.
        require(only==V5_PATH and expected[only]==V5_REV and
                [path for path in expected if os.path.lexists(aosp/path)]==[only],
                'unexpected partial candidate')
        selected = {only:V5_REV}
        args = (only,)
    verify_detached(guard,aosp,selected)
    print('V5_DETACHED_HEADS_VERIFIED',len(selected),flush=True)
    guard.run(aosp,sys.executable,'-B',str(launcher),'sync','--no-interleaved',
              '--local-only','--no-manifest-update','--fail-fast','-j','4',*args)
    verify_detached(guard,aosp,selected)
    print('V5_DETACHED_HEADS_PRESERVED',len(selected),flush=True)


def mount_sync_shm(hostroot, end):
    """Private POSIX semaphore storage for Repo sync, only before chroot."""
    require(os.getpid()==1 and os.geteuid()==0, 'private preparation namespace required')
    shm = real_directory(real_directory(hostroot)/'dev')/'shm'
    shm.mkdir(exist_ok=True)
    real_directory(shm)
    require(not mounted(shm) and not any(shm.iterdir()), 'occupied shared memory')
    subprocess.run(['mount','-t','tmpfs','-o','nosuid,nodev,noexec,size=16m,mode=1777',
                    'tmpfs',str(shm)],check=True,timeout=remaining(end))
    st = os.statvfs(shm)
    flags = os.ST_NODEV | os.ST_NOSUID | os.ST_NOEXEC
    require(mounted(shm) and st.f_flag & flags == flags and not st.f_flag & os.ST_RDONLY
            and 0 < st.f_blocks * st.f_frsize <= 16*1024**2
            and shm.stat().st_dev!=shm.parent.stat().st_dev
            and (shm.stat().st_mode & 0o7777)==0o1777, 'private tmpfs verification')


def verify_sync_ipc():
    """Exercise the exact primitive required by both Repo sync strategies."""
    import multiprocessing
    event = multiprocessing.get_context('fork').Event()
    require(not event.is_set(), 'unexpected initial event')
    event.set()
    require(event.wait(0), 'shared sync event failed')
    event.clear()
    require(not event.is_set(), 'shared sync event did not clear')
    print('V5_REPO_EVENT_PASS',flush=True)


def mount_worktree(hostroot, end):
    import modal_offline_repo as repo
    require(os.getpid()==1 and os.geteuid()==0, 'private namespace required')
    if not os.path.lexists(DEVICE_TOOLS):
        return
    src = real_directory(DEVICE_TOOLS)
    dest = real_directory(hostroot/CANDIDATE.relative_to('/')/repo.V5_PATH)
    require(not mounted(dest) and (src/'.git').is_symlink(), 'unexpected worktree bind')
    subprocess.run(['mount','--bind',str(src),str(dest)],check=True,timeout=remaining(end))
    require(mounted(dest) and os.path.samefile(src,dest) and
            (dest/'.git').resolve(strict=True)==hostroot/CANDIDATE.relative_to('/')/'.repo/projects'/(repo.V5_PATH+'.git'),
            'unexpected worktree target')


def capacity(path):
    real_directory(path)
    s = os.statvfs(path)
    require(not s.f_flag & (os.ST_RDONLY | os.ST_NOEXEC) and
            s.f_bavail * s.f_frsize >= 300 * GIB, "insufficient executable scratch space")


# Linux can create fallback tunnels even in a fresh network namespace.
# This inventory is for diagnosis only. No extra interface passes the gate.
FALLBACK_DEVICES = frozenset(('tunl0', 'gre0', 'gretap0', 'erspan0', 'sit0',
                              'ip6tnl0', 'ip6gre0', 'ip6gretap0', 'ip6erspan0',
                              'ip_vti0', 'ip6_vti0'))


def network_identity():
    ns = os.stat('/proc/self/ns/net')
    return f'{ns.st_dev}-{ns.st_ino}'


def network_status(proc, interfaces, routes4, routes6):
    names = [row.partition(':')[0].strip() for row in proc.splitlines()[2:] if row.strip()]
    actual = [name for _, name in interfaces]
    if len(set(names)) != len(names) or sorted(names) != sorted(actual):
        return 'INVENTORY'
    if 'lo' not in names:
        return 'NO_LOOPBACK'
    if (any(row.split()[:1] != ['lo'] for row in routes4.splitlines()[1:] if row.strip()) or
            any(row.split()[-1:] != ['lo'] for row in routes6.splitlines() if row.strip())):
        return 'ROUTE'
    extra = set(names) - {'lo'}
    if extra:
        return 'FALLBACK' if extra <= FALLBACK_DEVICES else 'EXTRA'
    return 'PASS'


class FallbackTunnelError(ValueError):
    """Reject a fresh namespace whose only extra devices are default tunnels."""


def verify_network(stage, parent):
    import socket
    require(stage in ('PROBE', 'CHILD', 'INSIDE'), 'network stage')
    here = network_identity()
    require(os.getpid() == 1 and os.geteuid() == 0 and parent and here != parent,
            'private network namespace required')
    net = Path('/proc/self/net')
    ipv6 = net / 'ipv6_route'
    interfaces = socket.if_nameindex()
    state = network_status((net / 'dev').read_text(), interfaces, (net / 'route').read_text(),
                           ipv6.read_text() if ipv6.exists() else '')
    require(here == network_identity(), 'network namespace changed')
    print('V5_NETWORK', stage, state, len(interfaces), flush=True)
    if stage == 'PROBE' and state == 'FALLBACK':
        raise FallbackTunnelError('network isolation missing')
    require(state == 'PASS', 'network isolation missing')
    return here


def probe_network(deadline):
    # Test the same unshare flags before the expensive read-only checkout.
    end = min(deadline, monotonic() + 20)
    cmd = ['unshare', '--mount', '--net', '--pid', '--fork', '--kill-child=SIGKILL',
           '--propagation', 'private', '--mount-proc', sys.executable, '-B',
           str(Path(__file__).resolve()), '--network-probe']
    result = subprocess.run(cmd, env=prep.ENV | {'ANDARIUM_PHASE_DEADLINE': repr(end),
                                                 'ANDARIUM_PARENT_NET': network_identity()},
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, timeout=remaining(end))
    sys.stdout.buffer.write(result.stdout)
    sys.stdout.buffer.flush()
    if result.returncode == 65 and result.stdout in {
            f'V5_NETWORK PROBE FALLBACK {n}\n'.encode() for n in range(2, len(FALLBACK_DEVICES)+2)}:
        raise FallbackTunnelError('network isolation missing')
    result.check_returncode()
    require(result.stdout == b'V5_NETWORK PROBE PASS 1\n', 'missing loopback proof')


@contextmanager
def report_compiler_exit():
    """Keep arguments, source paths and build output inside the guest."""
    try:
        yield
    except (subprocess.TimeoutExpired, TimeoutError):
        print('V5_CUTOFF BUILD_TIMEOUT', flush=True)
        raise
    except subprocess.CalledProcessError as exc:
        print('V5_CUTOFF BUILD_SIGNAL' if exc.returncode < 0 else 'V5_CUTOFF BUILD_EXIT', flush=True)
        raise


def wait_compiler(p, end):
    # A timeout in the parent can race the build subprocess's own timer.
    # A missing child report must never be interpreted as a successful build.
    try:
        status = p.wait(timeout=remaining(end))
    except (subprocess.TimeoutExpired, TimeoutError):
        print('V5_CUTOFF PARENT_TIMEOUT', flush=True)
        raise
    if status:
        print('V5_CUTOFF CHILD_SIGNAL' if status < 0 else 'V5_CUTOFF CHILD_EXIT', flush=True)
    require(status == 0, 'compiler failed')


def compile_inside(end):
    require(os.getpid() == 1 and os.geteuid() == 0 and
            0 < remaining(end) <= MAX_SECONDS, "isolated compiler required")
    require(verify_network('INSIDE', os.environ['ANDARIUM_PARENT_NET']) ==
            os.environ['ANDARIUM_CHILD_NET'], 'compiler network namespace changed')
    out = CANDIDATE / 'out'
    for path in (out, PRODUCT):
        capacity(path)
        require(mounted(path) and not any(path.iterdir()) and
                path.stat().st_dev != prep.COMPANIONS.stat().st_dev, "scratch isolation")
    require(out.stat().st_dev == PRODUCT.stat().st_dev, 'unexpected output volume')
    # Reuse the independent package state, manifest, kernel, LFS and
    # restored-source checks against the actual mounted candidate.
    import modal_offline_repo as repo
    with build_tools_input(Guard(min(180,int(remaining(end))),1), CANDIDATE, prep.PACK_INPUT/'objects'):
        repo.check_git_root(Guard(min(180,int(remaining(end))),1), CANDIDATE/repo.V5_PATH,
                            CANDIDATE, repo.V5_REV, repo.V5_TREE)
    prep.inside(min(1800, int(remaining(end))), LFS, GIT, verify=True)
    red, k = prep.COMPANIONS / 'producer', prep.COMPANIONS / 'Kernarium'
    kernel = prep.kernel_artifact_path(prep.COMPANIONS, installed=True)
    guard = Guard(min(1800, int(remaining(end))), LFS)
    code = check_repo_control(guard, CANDIDATE).parent
    script = derive(red, k, guard)
    with build_tools_input(guard, CANDIDATE, prep.PACK_INPUT / 'objects'):
        with (tempfile.NamedTemporaryFile(mode='w', dir=red / 'scripts', suffix='.sh') as f,
              tempfile.NamedTemporaryFile(mode='w', dir=red / 'scripts', suffix='.py') as policy):
            policy.write(host_policy(red))
            policy.flush()
            f.write(script)
            f.flush()
            guard.run(red, 'bash', '-n', f.name)
            env = guard.env | {'PATH': str(code) + os.pathsep + prep.ENV['PATH'],
                               'GOMAXPROCS': '21', 'GOMEMLIMIT': '32GiB',
                               'ANDARIUM_V5_POLICY': policy.name}
            # Attachment and script validation consumed their own short window.
            # Keep the checked alternate alive until the absolute compiler cutoff,
            # including the exit check in _attach_verified_pack.
            guard.remaining()
            guard.deadline = end
            print('V5_COMPILER_STARTED',flush=True)
            with compiler_metrics(), report_compiler_exit():
                subprocess.run(['bash', f.name, str(k), str(CANDIDATE), str(kernel),
                                str(PRODUCT / 'proof'), '1001', '--jobs', '21',
                                '--diagnostic-userdebug', '--use-prepared-source'],
                               cwd=red, env=env, stdin=subprocess.DEVNULL,
                               check=True, timeout=remaining(end))
            pinned(CANDIDATE / 'build/soong/cmd/soong_build/main.go', SOONG_MAIN)
    pinned(red / REL, ORIGINAL_SHA)
    pinned(k / VENDOR, VENDOR_SHA)
    remaining(end)


def child(end, deps, donor):
    require(os.getpid() == 1 and os.geteuid() == 0, 'namespace required')
    prep.verify_immutable_inputs(deps, donor, prep.PACK_INPUT)
    for src, target, ro in (
            (CANDIDATE, CANDIDATE, False), (BACKING / 'companions', prep.COMPANIONS, False),
            (deps, prep.DEPS, True), (donor, prep.DONOR, True), (prep.TOOLS, prep.TOOLS, True),
            (prep.PACK_INPUT, prep.PACK_INPUT, True),
            (SCRATCH / 'out', CANDIDATE / 'out', False),
            (SCRATCH / 'product', PRODUCT, False)):
        dst = ROOT / target.relative_to('/')
        prep.exact_mount(src, dst, end, readonly=ro)
        require(os.path.samefile(src, dst), 'bind identity differs')

    mount_worktree(ROOT, end)

    def mount(*args):
        subprocess.run(['mount', *args], check=True, timeout=remaining(end))

    mount('-t', 'proc', '-o', 'nosuid,nodev,noexec', 'proc', real_directory(ROOT / 'proc'))
    parent_net = os.environ['ANDARIUM_PARENT_NET']
    child_net = verify_network('CHILD', parent_net)
    dev = real_directory(ROOT / 'dev')
    for name in ('null', 'zero', 'random', 'urandom'):
        (dev / name).touch(exist_ok=False)
        mount('--bind', '/dev/' + name, dev / name)
    for name, target in [('fd', '/proc/self/fd'), ('stdin', 'fd/0'),
                         ('stdout', 'fd/1'), ('stderr', 'fd/2')]:
        (dev / name).symlink_to(target)
    (dev / 'shm').mkdir(exist_ok=True)
    mount('-t', 'tmpfs', '-o', 'nosuid,nodev,size=256m,mode=1777', 'tmpfs', real_directory(dev / 'shm'))
    cmd = ['chroot', str(ROOT), '/usr/bin/setpriv',
           '--bounding-set=-sys_admin,-sys_chroot,-sys_ptrace,-sys_rawio,-mknod,-net_admin,-net_raw',
           '--no-new-privs', '/bin/bash', '-euc',
           'bash /andarium-tools/modal_offline_host.sh /inputs/host "$1"; '
           'exec python3 -B /andarium-tools/modal_v5_compile.py --inside',
           'andarium', prep.HOST_SEAL]
    os.execvpe(cmd[0], cmd, prep.ENV | {'ANDARIUM_PHASE_DEADLINE': repr(end),
                                      'ANDARIUM_PARENT_NET': parent_net,
                                      'ANDARIUM_CHILD_NET': child_net})


def compile_detached(ident, root_input, deps, donor, deadline):
    """Consume the private preparation layer, never a retained or writable volume.

    Reserve 120 seconds within the guest deadline for synchronous detach.
    The caller must terminate the whole VM on any failure or ambiguity.
    """
    require(os.geteuid() == 0 and os.uname().machine == 'x86_64' and
            Path(__file__).resolve() == prep.TOOLS / 'modal_v5_compile.py', 'guest layout')
    require(math.isfinite(deadline) and 120 < remaining(deadline) <= MAX_SECONDS, 'deadline')
    end = deadline - 120
    prep.identity(ident)
    require(ident.get('phase') == 'source-prepared' and ident['kernel_sha256'] == prep.KERNEL_SHA,
            'not the prepared source')
    prep.verify_immutable_inputs(root_input, deps, donor, LOWER, prep.PACK_INPUT)
    nonoverlap(ROOT, SCRATCH, root_input, deps, donor, prep.PACK_INPUT, LOWER,
               CANDIDATE, IMAGE.parent, BACKING, prep.TOOLS)
    require(hash_image(IMAGE, SIZE, end) == ident['prepared_source_sha256'], 'layer changed')
    SCRATCH.mkdir(mode=0o700)
    require(SCRATCH.stat().st_dev == Path('/').stat().st_dev and not mounted(SCRATCH),
            'scratch must be on disposable root')
    capacity(SCRATCH)
    for name in ('out', 'product'):
        (SCRATCH / name).mkdir(mode=0o700)
    prep.stage(root_input, ROOT, min(1800, int(remaining(end))), published_seal=prep.ROOT_SEAL)
    attach(LOWER, IMAGE, BACKING, CANDIDATE, SIZE, end, fresh=False)
    try:
        prep.check_prepared(CANDIDATE.parent, phase='source-prepared')
        # Restore checks the completed input receipt, not a second reservation
        # for importing the already materialized source into the 8 GiB layer.
        receipt = prep.read_bounded_file(BACKING / 'companions' / prep.RECEIPT, 4096)
        require(json.loads(receipt) == dict(schema=1, pins=prep.PINS,
                dependency_seal=prep.SEAL, root_seal=prep.ROOT_SEAL,
                kernel_archive_sha256=prep.KERNEL_SHA,
                host_package_state_sha256=ident['toolchain_sha256']), 'toolchain identity')
        prep.verify_immutable_inputs(root_input, LOWER, deps, donor, prep.PACK_INPUT)
        cmd = ['unshare', '--mount', '--net', '--pid', '--fork', '--kill-child=SIGKILL',
               '--propagation', 'private', sys.executable, '-B', __file__, '--child', str(deps), str(donor)]
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, start_new_session=True,
                             env=prep.ENV | {'ANDARIUM_PHASE_DEADLINE': repr(end),
                                             'ANDARIUM_PARENT_NET': network_identity()})
        try:
            wait_compiler(p, end)
        finally:
            if p.poll() is None:
                os.killpg(p.pid, signal.SIGKILL)
                p.wait(timeout=remaining(deadline))
        remaining(end)
    finally:
        detach(BACKING, CANDIDATE, IMAGE, SIZE, deadline)
    target = SCRATCH / 'out' / TARGET
    proof = real_directory(SCRATCH / 'product/proof')
    require(target.resolve(strict=True) == target and target.is_file() and
            target.stat().st_size > 0, 'missing target-files')
    remaining(deadline)
    return target, proof


def build_from_retained(deadline):
    """One invocation in an externally admitted VM. No persistent writer.

    The caller stages the two recovered files on disposable root at
    /andarium-input-stage/objects/pack. A controller must independently
    reserve and authenticate output delivery before invoking this function.
    """
    import modal_prepare_guest as guest
    from modal_changed_layer import readonly_mount, run
    from modal_compact_topology import reject_nested
    from modal_offline_repo import verify_pack_input
    require(math.isfinite(deadline) and 0 < remaining(deadline) <= MAX_SECONDS and
            os.geteuid() == 0 and os.uname().machine == 'x86_64' and
            Path(__file__).resolve() == prep.TOOLS / 'modal_v5_compile.py', 'guest required')
    # This is local exclusion only. External single-use ownership is mandatory.
    Path('/andarium-v5-compiler-consumed').touch(mode=0o600, exist_ok=False)
    capacity(Path('/'))
    probe_network(deadline)
    origin = real_directory(Path('/andarium-input-stage'))
    require(origin.stat().st_dev == Path('/').stat().st_dev and not mounted(origin) and
            {p.name for p in origin.iterdir()} == {'objects'}, 'unexpected input staging')
    reject_nested(origin)
    retained = readonly_mount(guest.RETAINED)
    reject_nested(guest.RETAINED)
    # Allow for cold source image reads without extending the VM or cleanup deadline.
    cutoff = min(deadline - 120, monotonic() + 600)
    remaining(cutoff)
    prep.PACK_INPUT.mkdir(mode=0o700)
    run(cutoff, 'mount', '--bind', str(origin), str(prep.PACK_INPUT))
    try:
        run(cutoff, 'mount', '-o', 'remount,bind,ro,nodev,nosuid', str(prep.PACK_INPUT))
        pack = readonly_mount(prep.PACK_INPUT)

        def check_views():
            require(readonly_mount(guest.RETAINED) == retained and
                    readonly_mount(prep.PACK_INPUT) == pack and
                    os.path.samefile(origin, prep.PACK_INPUT), 'input view changed')
            reject_nested(guest.RETAINED)
            reject_nested(prep.PACK_INPUT)

        check_views()
        verify_pack_input(Guard(int(remaining(cutoff)), 1), prep.PACK_INPUT / 'objects')
        guest.preflight_inputs(cutoff, guest.ROOT_INPUT, guest.DEPS,
                               guest.RETAINED / guest.MANIFEST, check_views)
        from modal_existing_input_evidence import pins, CAP as MANIFEST_CAP
        from modal_offline_repo import read_bounded_file
        manifest=pins(read_bounded_file(guest.RETAINED/guest.MANIFEST,MANIFEST_CAP))
        require(manifest[GRPC_PATH]==GRPC_REV,'unverified snapshot revision')
        isolate_inherited_locks(Guard(int(remaining(cutoff)),1),LOWER,CANDIDATE,BACKING,
                                GRPC_PATH,GRPC_REV)
        check_views()
        project_guard = Guard(min(180,int(remaining(deadline)-120)),1)
        with build_tools_input(project_guard,CANDIDATE,prep.PACK_INPUT/'objects'):
            stage_worktree(project_guard,CANDIDATE,DEVICE_TOOLS)
        check_views()
        ident = prep.prepare_detached(guest.ROOT_INPUT, guest.HOSTROOT, LOWER, IMAGE, BACKING,
                                      CANDIDATE, guest.DEPS, guest.DONOR, SIZE,
                                      min(deadline - 120, monotonic() + 1800), LFS, GIT,
                                      companion_donor=guest.RETAINED)
        check_views()
        result = compile_detached(ident, guest.ROOT_INPUT, guest.DEPS, guest.DONOR, deadline - 60)
        check_views()
        return result
    finally:
        # No forced/lazy detach and no persistent writes on any failure.
        if mounted(LOWER) and not mounted(CANDIDATE) and not mounted(BACKING):
            run(deadline, 'umount', str(LOWER))
        run(deadline, 'umount', str(prep.PACK_INPUT))


if __name__ == '__main__':
    cutoff = float(os.environ['ANDARIUM_PHASE_DEADLINE'])
    require(math.isfinite(cutoff) and 0 < remaining(cutoff) <= MAX_SECONDS, 'invalid cutoff')
    if sys.argv[1:] == ['--network-probe']:
        try:
            verify_network('PROBE', os.environ['ANDARIUM_PARENT_NET'])
        except FallbackTunnelError:
            raise SystemExit(65) from None
    elif sys.argv[1:] == ['--inside']:
        compile_inside(cutoff)
    elif len(sys.argv) == 4 and sys.argv[1] == '--child':
        child(cutoff, Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        raise SystemExit('private compiler entry only')
