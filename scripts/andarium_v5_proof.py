"""Accept the four Android proof files for the device build only after pinned readback."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import stat
import sys
import zipfile

FILES = ('release-manifest.json', 'guest/system.img', 'boot/kernel-command-line.txt',
         'guest/partition-layout.json')
MIB = 1024**2
CAP = 1536*MIB


def need(ok, why):
    if not ok:
        raise ValueError(why)


def receipt_info(receipt, expected):
    raw = receipt.read_bytes()
    need(0 < len(raw) <= 2048 and hashlib.sha256(raw).hexdigest() == expected,
         'Android receipt differs from the independently verified run')
    data = json.loads(raw)
    keys = {'proof.zip','target_sha256','disk_sha256'}
    need(set(data) in (keys, keys | {'target-files.zip'}), 'unexpected Android outputs')
    total = 65536
    for name in ('proof.zip','target-files.zip'):
        if name in data:
            size, sha = data[name]
            need(type(size) is int and 0 < size <= CAP-total and re.fullmatch('[0-9a-f]{64}',sha),
                 'unbounded Android artifact')
            total += size
    if 'target-files.zip' in data:
        need(data['target-files.zip'][1] == data['target_sha256'], 'target receipt differs')
    for field in ('disk_sha256','target_sha256'):
        need(re.fullmatch('[0-9a-f]{64}',data[field]),'invalid producer digest')
    return data


def restore(incoming, expected, root):
    need(not root.exists() and not root.is_symlink(), 'output must be fresh')
    data = receipt_info(incoming/'receipt.json',expected)
    archive = incoming/'proof.zip'
    size, digest = data['proof.zip']
    need(archive.is_file() and not archive.is_symlink() and archive.stat().st_size == size,
         'incorrect proof archive')
    with archive.open('rb') as stream:
        need(hashlib.file_digest(stream,'sha256').hexdigest() == digest,'unverified archive')
    with zipfile.ZipFile(archive) as z:
        need(tuple(z.namelist()) == FILES, 'missing or additional proof member')
        lengths = {f.filename:f.file_size for f in z.infolist()}
        for f in z.infolist():
            maximum = 4096*MIB if f.filename == FILES[1] else 4*MIB
            need(stat.S_ISREG(f.external_attr >> 16) and 0 < f.file_size <= maximum and
                 f.compress_type == zipfile.ZIP_DEFLATED, 'unexpected archive entry')
        need(shutil.disk_usage(root.parent).free > 3*sum(lengths.values())+size+2048*MIB,
             'insufficient temporary disk for guest, device app and IPA')
        root.mkdir(mode=0o700)
        for name in FILES:
            dest = root/name
            dest.parent.mkdir(exist_ok=True)
            with z.open(name) as src, dest.open('xb') as dst:
                shutil.copyfileobj(src,dst,1024**2)
            need(dest.stat().st_size == lengths[name],'proof member length mismatch')
    manifest = json.loads((root/FILES[0]).read_bytes())
    producer = manifest['producer']
    need(manifest['release_id'] == 'unsigned-proof-red-v17-1001-userdebug' and
         manifest['android']['build_number'] == 1001 and
         producer['target_files_sha256'] == data['target_sha256'] and
         producer['system_disk_sha256'] == data['disk_sha256'], 'wrong build or substituted disk')
    # Authenticate the disk before source integration. The full app gate
    # checks host modifications after first_build has applied the overlays.
    from verify_red_android17_guest import inspect
    record = inspect(root)
    need(record['system_disk_sha256'] == data['disk_sha256'], 'unverified Android disk')
    print('ANDROID_DISK_VERIFIED', record['system_disk_sha256'])


if __name__ == '__main__':
    src, seal, output = sys.argv[1:]
    restore(Path(src).resolve(strict=True),seal,Path(output))
