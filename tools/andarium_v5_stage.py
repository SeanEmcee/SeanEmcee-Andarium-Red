"""One bounded source upload and one independent guest verification command."""
import hashlib
import json
from pathlib import Path
from modal_changed_layer import remaining
from modal_compact_execution import NAMES, SOURCE_CAP, TOOLS, seals

# Use a raw concatenation and a trusted controller-side index. No unpacker,
# filenames, script or commands are taken from the uploaded bytes.
VERIFY = r"""
import hashlib, json, os, pathlib, re, stat, sys
def require(ok):
    if not ok:
        raise ValueError("source staging rejected")
root = pathlib.Path(sys.argv[1])
source = root / '.v5-source'
entries = json.loads(sys.argv[2])
require(root.resolve(strict=True) == root and root.is_dir())
total = sum(n for _, n, _ in entries)
require(0 < total <= 4194304 and len(entries) == 29)
with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as f:
    info = os.fstat(f.fileno())
    require(stat.S_ISREG(info.st_mode) and info.st_size == total and info.st_nlink == 1)
    raw = f.read(total + 1)
require(len(raw) == total and hashlib.sha256(raw).hexdigest() == sys.argv[3])
pos = 0
for name, n, digest in entries:
    require(re.fullmatch(r'modal_[a-z_0-9]+\.(py|sh)', name) and n > 0)
    part = raw[pos:pos+n]
    require(hashlib.sha256(part).hexdigest() == digest)
    with (root/name).open('xb') as out:
        require(out.write(part) == n)
    pos += n
for name, n, digest in entries:
    with (root/name).open('rb') as f:
        require(hashlib.sha256(f.read(n+1)).hexdigest() == digest)
source.unlink()
print('STAGED', hashlib.sha256(sys.argv[2].encode()).hexdigest())
"""


def stage(sb, files, scratch, end, text_exec):
    hashes = seals(files)
    _send(sb, files, scratch, end, text_exec, NAMES, hashes)


# A different, pinned bundle for the read-only guest. Omit the spent
# compact writer entry entirely. Never change its protocol or receipts.
COMPILER_INDEX = "babc879f137909532f1d50931b40adb7e154316e453d0bc07c7b7e1b15f04cd8"


def compiler_bundle(root):
    from modal_compact_execution import ENTRY
    root = Path(root).resolve(strict=True)
    if NAMES[-1] != ENTRY or ENTRY != "modal_compact_entry.py":
        raise ValueError('compact entry changed')
    names = NAMES[:-1] + ('modal_v5_compile.py',)
    files = {}
    used = 0
    for name in names:
        path = root / name
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError('unreviewed guest path')
        used += path.stat().st_size
        if used > SOURCE_CAP:
            raise ValueError('oversized compiler tools')
        files[name] = path.read_bytes()
    # Extend only this compiler's sealed private namespace setup. The
    # historical compact controller still loads its original source bytes.
    name = 'modal_isolated_prepare.py'
    old = files[name]
    anchor = b"    proc=real_directory(hostroot/'proc')"
    if (hashlib.sha256(old).hexdigest() !=
            'a21f679dcfe7b63af1c0def419b0829c8b9cafac4d54ba4367c0efe415d763dd'
            or old.count(anchor) != 1):
        raise ValueError('private setup changed')
    files[name] = old.replace(anchor, b'    from modal_v5_compile import mount_worktree, mount_sync_shm\n'
                              b'    mount_worktree(hostroot, end)\n'
                              b'    mount_sync_shm(hostroot, end)\n' + anchor)
    bootstrap = b'        install_kernel(DEPS/'
    if files[name].count(bootstrap) != 1:
        raise ValueError('private producer bootstrap changed')
    files[name] = files[name].replace(bootstrap,
        b'        from modal_v5_compile import verify_sync_ipc\n'
        b'        verify_sync_ipc()\n' + bootstrap)
    # Keep the original verifier intact outside the sealed V5 guest.
    verifier = 'modal_restored_base_verify.py'
    original = files[verifier]
    lookup = b"        if git(path, 'cat-file', '-t', revision, timeout=remaining()) != 'commit':"
    if (hashlib.sha256(original).hexdigest() !=
            'cc279e252f86c6b392dcd8043d38b2be49fc90189e8b9a0ef2087ad000e013d7'
            or original.count(lookup) != 1):
        raise ValueError('base verifier changed')
    files[verifier] = original.replace(lookup,
        b'        from modal_v5_compile import pinned_commit_type\n'
        b"        if pinned_commit_type(git, path, name, revision, deadline) != 'commit':")
    compile(files[verifier], verifier, 'exec')
    # Process 16 read-only operations at once and drain
    # the entire window before any serial import or LFS materialization.
    # This leaves the original four-reader compact path unchanged.
    repo = 'modal_offline_repo.py'
    data = files[repo]
    if hashlib.sha256(data).hexdigest() != '1f6c8e044d3ea63111c75e9873618df78151e628f3ce347e448a3a300d52c64e':
        raise ValueError('offline reader changed')
    # Only status is entirely read-only. Inventory and LFS keep the
    # batch boundaries that separate discovery from serial writes.
    edits = (
        (b'def lfs_entries(guard, project):\n',
         b'def lfs_entries(guard, project, boundary=None):\n'
         b'    from modal_v5_compile import RUST_PROJECT, RUST_DB, RUST_OID, verify_rust_db\n'
         b'    rust = boundary is not None and project == boundary / RUST_PROJECT\n'
         b'    if rust:\n'
         b'        verify_rust_db(guard, project)\n'),
        (b'    entries=lfs_entries(guard,project)\n',
         b'    entries=lfs_entries(guard,project,boundary)\n'),
        (b'        entries=lfs_entries(reader,project)\n',
         b'        entries=lfs_entries(reader,project,aosp)\n'),
        (b'        if guard.bytes+size>guard.limit:\n',
         b'        if rust and name == RUST_DB:\n'
         b'            if (oid,size) != (RUST_OID,1803816):\n'
         b"                raise ValueError('Rust database pointer differs')\n"
         b'            continue\n'
         b'        if guard.bytes+size>guard.limit:\n'),
        (b"        source=(payload_root/oid if source_layout=='sealed' else\n"
         b"                payload_root/relative_project/name)\n"
         b"        if not source.resolve(strict=True).is_relative_to(payload_root):\n"
         b"            raise ValueError('LFS source escaped donor root')\n",
         b"        from contextlib import nullcontext\n"
         b"        from modal_v5_compile import retained_lfs_input\n"
         b"        selected=(nullcontext(payload_root/oid) if source_layout=='sealed' else\n"
         b"                  retained_lfs_input(guard,payload_root,relative_project,name,oid,size))\n"),
        (b"                verify_payload(guard,source,oid,size,sink=sink)\n",
         b"                with selected as source:\n"
         b"                    if not source.resolve(strict=True).is_relative_to(payload_root):\n"
         b"                        raise ValueError('LFS source escaped donor root')\n"
         b"                    verify_payload(guard,source,oid,size,sink=sink)\n"),
        (b'    with closing(_project_batches(guard,expected,inspect)) as batches:\n'
         b'        for _ in batches:\n            guard.remaining()',
         b'    from modal_v5_compile import check_worktrees\n'
         b'    check_worktrees(guard,expected,inspect)'),
        (b"'sync','--local-only',", b"'sync','--no-interleaved','--local-only',"),
        (b'    sync_local(guard,aosp,launcher)\n',
         b'    print("V5_REPO_SYNC_BEGIN",flush=True)\n'
         b'    from modal_v5_compile import pinned_tag_view, sync_detached\n'
         b'    try:\n        with pinned_tag_view(guard,aosp,read_bounded_file(base,CAP),repo):\n'
         b'            sync_detached(guard,aosp,launcher,expected)\n'
         b'    except subprocess.CalledProcessError as exc:\n'
         b'        print("V5_REPO_SYNC_EXIT",exc.returncode,flush=True)\n        raise\n'
         b'    except (subprocess.TimeoutExpired,TimeoutError):\n'
         b'        print("V5_REPO_SYNC_TIMEOUT",flush=True)\n        raise\n'
         b'    print("V5_REPO_SYNC_PASS",flush=True)\n'),
        (b'At most four read-only checks', b'At most sixteen read-only checks'),
        (b'Bound discovery to four readers', b'Bound discovery to sixteen readers'),
        (b'ThreadPoolExecutor(max_workers=4)', b'ThreadPoolExecutor(max_workers=16)'),
        (b'range(0,len(entries),4)', b'range(0,len(entries),32)'),
        (b'entries[offset:offset+4]', b'entries[offset:offset+32]'),
        (b"        if guard.git(aosp/path,'status','--porcelain','--untracked-files=normal'):",
         b"        status=guard.git(aosp/path,'status','--porcelain','--untracked-files=normal')\n"
         b"        if status:\n"
         b"            codes=[line[:2] for line in status.splitlines()]\n"
         b"            print('V5_DIRTY',hashlib.sha256(path.encode()).hexdigest(),len(codes),"
         b"codes.count(b' D'),codes.count(b'D '),codes.count(b' M'),codes.count(b'??'),flush=True)"),
    )
    for before, after in edits:
        if data.count(before) != 1:
            raise ValueError('offline reader anchor')
        data = data.replace(before, after)
    compile(data, repo, 'exec')
    files[repo] = data
    if sum(map(len, files.values())) > SOURCE_CAP:
        raise ValueError('oversized compiler bundle')
    compile(files[name], name, 'exec')
    hashes = {k: hashlib.sha256(v).hexdigest() for k, v in files.items()}
    index = json.dumps([(k, len(files[k]), hashes[k]) for k in names], separators=(',', ':'))
    if hashlib.sha256(index.encode()).hexdigest() != COMPILER_INDEX:
        raise ValueError('compiler bundle differs from reviewed code')
    return files, names, hashes


def stage_compiler(sb, scratch, end, text_exec):
    files, names, hashes = compiler_bundle(Path(__file__).parent)
    _send(sb, files, scratch, end, text_exec, names, hashes)


def _send(sb, files, scratch, end, text_exec, names, hashes):
    index = json.dumps([(k, len(files[k]), hashes[k]) for k in names], separators=(',', ':'))
    payload = b''.join(files[k] for k in names)
    if len(names) != 29 or len(payload) > SOURCE_CAP or len(index) > 8192:
        raise ValueError('unreviewed source bundle')
    path = Path(scratch) / 'v5-source'
    with path.open('xb') as out:
        out.write(payload)
    remaining(end)
    sb.filesystem.copy_from_local(path, str(TOOLS/'.v5-source'))
    remaining(end)
    receipt = text_exec(sb, ['python3', '-I', '-S', '-B', '-c', VERIFY, str(TOOLS), index,
                             hashlib.sha256(payload).hexdigest()], end, 256)
    if receipt.split() != ['STAGED', hashlib.sha256(index.encode()).hexdigest()]:
        raise ValueError('source readback mismatch')
    remaining(end)
