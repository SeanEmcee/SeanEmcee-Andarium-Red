"""Local staging of a previously sealed, uncompressed PAX checkpoint.

Never merge into a live source tree. Caller must quiesce all writers, reserve
archive + extracted bytes + filesystem overhead, verify the independent
transport seal before extraction, and run the original source/kernel verifiers
before promotion. Absolute/external links and special files fail closed.
"""
from decimal import Decimal
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sys
import tarfile
import tempfile

EXPECTED_CHECKPOINT = {"schema": 1, "red_revision": "9c8ef6179fc2eac39b206f6afdd2beff350aa999",
                       "build_number": "1001", "diagnostic_userdebug": True,
                       "kernarium": "fbe12ee72d195f0241c4fc24090a98b259026604"}


def member_path(name):
    parts = name.split('/')
    if not name or any(p in ('', '.', '..') for p in parts) or '\x00' in name:
        raise ValueError('unsafe or noncanonical archive path')
    return PurePosixPath(name)


def metadata(member):
    mode = member.mode & 0o7777
    if mode & 0o7000:
        raise ValueError('special mode rejected')
    stamp = Decimal(str(member.pax_headers.get('mtime', member.mtime))) * 10**9
    if not stamp.is_finite() or stamp != stamp.to_integral_value() or not -(2**63) <= stamp < 2**63:
        raise ValueError('invalid timestamp')
    return mode, int(stamp)


def apply_metadata(path, mode, ns, *, symlink=False):
    if not symlink:
        os.chmod(path, mode)
    os.utime(path, ns=(ns, ns), follow_symlinks=False)


def stage_archive(archive, parent, *, roots, max_bytes, max_entries, check):
    """Return a fresh private directory only after validation and caller check.

    `max_bytes` bounds regular-file payload, not disk allocation; callers must
    additionally reserve inode/metadata overhead, staging archive and free space.
    No automatic activation, merge, chown, or provider operations.
    """
    if type(max_bytes) is not int or max_bytes <= 0 or type(max_entries) is not int or max_entries <= 0:
        raise ValueError('invalid staging limits')
    roots = set(roots)
    if not roots or any(len(member_path(x).parts) != 1 for x in roots):
        raise ValueError('invalid approved roots')
    stage = Path(tempfile.mkdtemp(prefix='.andarium-stage-', dir=parent)).resolve()
    known, dirs, links = {}, [], []
    total = 0
    try:
        stream = None if isinstance(archive, (str, bytes, os.PathLike)) else archive
        with tarfile.open(name=archive if stream is None else None, fileobj=stream, mode='r|') as tar:
            for member in tar:
                name = member_path(member.name)
                if name.parts[0] not in roots or name in known or len(known) >= max_entries:
                    raise ValueError('unexpected, duplicate or excessive archive entry')
                if len(name.parts) > 1 and known.get(name.parent, (None,))[0] != 'dir':
                    raise ValueError('parent is not an earlier real directory')
                if len(name.parts) == 1 and not member.isdir():
                    raise ValueError('root must be a directory')
                if member.sparse is not None or any(k.startswith(('GNU.sparse', 'SCHILY.xattr', 'SCHILY.acl', 'RHT.security.')) for k in member.pax_headers):
                    raise ValueError('unsupported sparse or extended metadata')
                mode, ns = metadata(member)
                target = stage.joinpath(*name.parts)
                if member.isdir():
                    target.mkdir(mode=0o700)
                    dirs.append((target, mode, ns))
                    kind = 'dir'
                elif member.isreg():
                    if member.size < 0 or member.size > max_bytes - total:
                        raise ValueError('expanded checkpoint exceeds reservation')
                    with tar.extractfile(member) as source, target.open('xb') as sink:
                        remaining = member.size
                        while remaining:
                            block = source.read(min(1024 * 1024, remaining))
                            if not block or sink.write(block) != len(block):
                                raise OSError('short archive read or write')
                            remaining -= len(block)
                    total += member.size
                    apply_metadata(target, mode, ns)
                    kind = 'file'
                elif member.issym():
                    if not member.linkname or member.linkname.startswith('/') or '\x00' in member.linkname:
                        raise ValueError('absolute or invalid symlink')
                    target.symlink_to(member.linkname)
                    links.append(target)
                    apply_metadata(target, mode, ns, symlink=True)
                    kind = 'symlink'
                elif member.islnk():
                    original = member_path(member.linkname)
                    if known.get(original) != ('file', mode, ns):
                        raise ValueError('hardlink does not name matching earlier regular file')
                    os.link(stage.joinpath(*original.parts), target, follow_symlinks=False)
                    kind = 'file'
                else:
                    raise ValueError('special archive entry rejected')
                known[name] = (kind, mode, ns)
        if any(known.get(PurePosixPath(r), (None,))[0] != 'dir' for r in roots):
            raise ValueError('missing required root')
        # Never traverse a symlink while extracting. Validate final link graph
        # before the stage is exposed, including links through other links.
        for link in links:
            if not link.resolve(strict=False).is_relative_to(stage):
                raise ValueError('symlink escapes staging tree')
        # tar can stop at its end marker before the verified transport ends.
        # Exhaust the stream so a corrupt tail cannot produce a usable stage.
        if stream is not None:
            while stream.read(1024 * 1024):
                pass
        for path, mode, ns in reversed(dirs):
            apply_metadata(path, mode, ns)
        check(stage)
        return stage
    except BaseException:
        for path, _, _ in dirs:
            os.chmod(path, 0o700)
        shutil.rmtree(stage)
        raise


def check_prepared(stage, *, phase='build-resume'):
    """Check exact marker and phase-specific layout, not full source integrity."""
    if phase not in ('source-prepared','build-resume'):
        raise ValueError('unknown checkpoint phase')
    source = stage / 'aosp17'
    marker = source / '.andarium-red-source-checkpoint.json'
    if marker.is_symlink() or not marker.is_file() or marker.stat().st_size > 4096:
        raise ValueError('prepared marker missing or invalid')
    if json.loads(marker.read_text()) != EXPECTED_CHECKPOINT:
        raise ValueError('prepared source identity mismatch')
    out = source / 'out' / 'andarium-red-userdebug'
    for path in (source, source / '.repo'):
        if path.is_symlink() or not path.is_dir():
            raise ValueError('prepared source directory missing')
    if phase == 'source-prepared':
        output = source / 'out'
        if output.is_symlink() or (output.exists() and (not output.is_dir() or any(output.iterdir()))):
            raise ValueError('source-only checkpoint contains output')
    else:
        for path in (source / 'out', out):
            if path.is_symlink() or not path.is_dir():
                raise ValueError('prepared source/output directory missing')


def selftest():
    import io
    import subprocess
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp)
        src = base / 'input'
        src.mkdir()
        aosp = src / 'aosp17'
        out = aosp / 'out' / 'andarium-red-userdebug'
        out.mkdir(parents=True)
        (aosp / '.repo').mkdir()
        (aosp / '.andarium-red-source-checkpoint.json').write_text(json.dumps(EXPECTED_CHECKPOINT))
        (aosp / 'input').write_text('original')
        (aosp / 'build.ninja').write_text('builddir = out/andarium-red-userdebug\nrule copy\n  command = cp $in $out\nbuild out/andarium-red-userdebug/artifact: copy input\n')
        subprocess.check_call(['ninja'], cwd=aosp)
        artifact = out / 'artifact'
        artifact.chmod(0o751)
        stamp = 1700000000123456789
        os.utime(artifact, ns=(stamp, stamp))
        os.utime(aosp / 'input', ns=(stamp-1, stamp-1))
        # Rebuild once so the Ninja log matches the modified input timestamp.
        subprocess.check_call(['ninja'], cwd=aosp)
        artifact.chmod(0o751)
        expected_ns = artifact.stat().st_mtime_ns
        os.link(artifact, out / 'hard')
        (out / 'sym').symlink_to('artifact')
        (out / 'relative').symlink_to('../../input')
        archive = base / 'checkpoint.tar'
        subprocess.check_call(['tar', '--format=pax', '-cf', str(archive), '-C', str(src), 'aosp17'])
        kwargs = dict(roots={'aosp17'}, max_bytes=1024**2, max_entries=100, check=check_prepared)
        stage = stage_archive(archive, base, **kwargs)
        restored = stage / 'aosp17' / 'out' / 'andarium-red-userdebug'
        assert (restored / 'artifact').stat().st_mtime_ns == expected_ns
        assert (restored / 'artifact').stat().st_mode & 0o777 == 0o751
        assert os.path.samefile(restored / 'artifact', restored / 'hard')
        assert (restored / 'sym').readlink() == Path('artifact')
        assert (restored / 'relative').read_text() == 'original'
        # Use the same absolute source path for actual Ninja resume.
        aosp.rename(src / 'previous')
        (stage / 'aosp17').rename(aosp)
        assert 'no work to do' in subprocess.check_output(['ninja'], cwd=aosp, text=True)
        def reject(path, **changes):
            before = set(base.glob('.andarium-stage-*'))
            try:
                stage_archive(path, base, **(kwargs | changes))
            except (ValueError, OSError, tarfile.TarError):
                assert set(base.glob('.andarium-stage-*')) == before
                return
            raise AssertionError('unsafe archive accepted')
        reject(archive, max_bytes=1)
        reject(archive, max_entries=1)
        reject(archive, roots={'aosp17', 'Kernarium'})
        for i, (name, kind, link) in enumerate((('../outside', tarfile.REGTYPE, ''), ('/absolute', tarfile.REGTYPE, ''), ('aosp17/escape', tarfile.SYMTYPE, '../../outside'), ('aosp17/escape', tarfile.SYMTYPE, '/etc'), ('aosp17/escape', tarfile.LNKTYPE, '../outside'), ('aosp17/pipe', tarfile.FIFOTYPE, ''))):
            bad = base / f'bad-{i}.tar'
            with tarfile.open(bad, 'w', format=tarfile.PAX_FORMAT) as t:
                root = tarfile.TarInfo('aosp17'); root.type = tarfile.DIRTYPE; t.addfile(root)
                item = tarfile.TarInfo(name); item.type = kind; item.linkname = link; t.addfile(item)
            reject(bad, check=lambda _: None)
        bad = base / 'symlink-child.tar'
        with tarfile.open(bad, 'w') as t:
            root = tarfile.TarInfo('aosp17'); root.type = tarfile.DIRTYPE; t.addfile(root)
            link = tarfile.TarInfo('aosp17/link'); link.type = tarfile.SYMTYPE; link.linkname = '.'; t.addfile(link)
            file = tarfile.TarInfo('aosp17/link/child'); file.size = 1; t.addfile(file, io.BytesIO(b'x'))
        reject(bad, check=lambda _: None)
        assert (src / 'previous' / 'input').read_text() == 'original'
    print('PASS: staged PAX recovery, exact metadata, internal symlink/hardlink, real Ninja resume and unsafe/oversize archive rejection; local only')


if __name__ == '__main__':
    if sys.argv[1:] == ['--selftest']:
        selftest()
    else:
        raise SystemExit('local tests only; no provider or activation entry point')
