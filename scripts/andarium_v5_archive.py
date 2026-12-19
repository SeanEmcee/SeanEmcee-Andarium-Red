#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Seal the already verified device app without a second expanded system disk."""
import hashlib
import os
from pathlib import Path
import stat
import tempfile
import zipfile


def regular_files(root):
    if root.is_symlink() or not root.is_dir():
        raise ValueError('physical directory required')
    def fail(exc):
        raise exc
    for base, directories, files in os.walk(root, onerror=fail):
        for entry in directories + files:
            path = Path(base) / entry
            mode = path.lstat().st_mode
            if stat.S_ISDIR(mode):
                continue
            if not stat.S_ISREG(mode) or '\\' in entry:
                raise ValueError('unsupported bundle entry '+str(path))
            yield path.relative_to(root).as_posix(), path


def digest(stream):
    h = hashlib.sha256()
    for part in iter(lambda: stream.read(4 * 1024**2), b''):
        h.update(part)
    return h.digest()


def verify_members(archive, files):
    with zipfile.ZipFile(archive) as z:
        if len(z.infolist()) != len(files) or set(z.namelist()) != set(files):
            raise ValueError('duplicate, absent or unexpected archive entry')
        for name, source in files.items():
            entry = z.getinfo(name)
            original = source.lstat()
            if (not stat.S_ISREG(original.st_mode) or entry.file_size != original.st_size
                    or (entry.external_attr >> 16) != original.st_mode):
                raise ValueError('file or permission mismatch '+name)
            with source.open('rb') as a, z.open(entry) as b:
                if digest(a) != digest(b):
                    raise ValueError('archive contents changed '+name)


def write_verified(target, files, check_membership=None):
    with tempfile.TemporaryDirectory(dir=target.parent) as stage:
        temp = Path(stage)/'bundle.zip'
        with zipfile.ZipFile(temp, 'x', compression=zipfile.ZIP_DEFLATED,
                             compresslevel=5, allowZip64=True) as z:
            for name in sorted(files):
                z.write(files[name], name)
        verify_members(temp, files)
        if check_membership is not None and not check_membership():
            raise ValueError('application membership changed')
        with temp.open('r+b') as stream:
            os.fsync(stream.fileno())
        os.link(temp, target)


def package(app, target):
    if app.name != 'Andarium.app' or target.parent.resolve().is_relative_to(app.resolve()):
        raise ValueError('invalid application or destination')
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    payload = dict(regular_files(app))
    required = ['Info.plist', 'Andarium', 'andarium-system/release-manifest.json',
                'andarium-system/guest/partition-layout.json', 'andarium-system/guest/system.img',
                'andarium-system/boot/kernel-command-line.txt']
    for module in ('KRuntime_Android_6_18_4K', 'MesaEGL', 'MesaGallium', 'KosmicKrisp'):
        required.extend(f'Frameworks/{module}.framework/{name}' for name in (module, 'Info.plist'))
    for name in required:
        if name not in payload or not payload[name].stat().st_size:
            raise ValueError('missing full-host component '+name)
    files = {'Payload/Andarium.app/'+name:path for name,path in payload.items()}
    write_verified(target, files, lambda: dict(regular_files(app)) == payload)
    print('IPA_READBACK_PASS files='+str(len(files)))
