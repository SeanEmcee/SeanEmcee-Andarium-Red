"""Restore the exact public input into a new isolated project and run its Ninja."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import time
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import andarium_v5_build_tools as project
from andarium_v5_build_tools import need, left, git
from modal_offline_repo import Guard, check_git_root, verify_pinned_inventory

ARCHIVE = '8d0deca8185a4acfcd7df930f891f64e3d0a1b7162f199f4932c2a2d9a4336e3'
RECEIPT = '893c830e761a5d530d560829fa7378e3c5fb34a501dc40a19adf857714378597'
PACK = '4215334222199a44bb43d376c3ec060464aded4dac8fec498be68fbe0626dbf0'
PATH = 'prebuilts/build-tools'


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def restore(archive, root, end):
    need(archive.stat().st_size == 400642279 and digest(archive) == ARCHIVE,
         'incorrect input artifact')
    root.mkdir(mode=0o700)
    incoming = root / 'source.pack'
    pins = project.production_pins()
    with zipfile.ZipFile(archive) as source:
        need(len(source.infolist()) == 3, 'unexpected input set')
        need(source.getinfo('receipt.json').file_size < project.MiB, 'oversized receipt')
        raw = source.read('receipt.json')
        need(project.sha(raw) == RECEIPT, 'receipt mismatch')
        prior = json.loads(raw)
        key = prior['pack_git_checksum']
        need(project.HEX.fullmatch(key) and prior['revision'] == pins.rev and prior['root'] == pins.root,
             'source differs')
        prefix = 'recovered.git/objects/pack/pack-' + key
        need(set(source.namelist()) == {'receipt.json', prefix+'.idx', prefix+'.pack'}, 'unexpected path')
        entry = source.getinfo(prefix+'.pack')
        need(entry.file_size == 400215705, 'pack size differs')
        with source.open(entry) as stream, incoming.open('xb') as output:
            shutil.copyfileobj(stream, output, 1024*1024)
    need(digest(incoming) == PACK, 'pack mismatch')
    # Rebuild the index locally and refuse any existing project or alternate.
    control = root / '.repo' / 'projects' / (PATH + '.git')
    tree = root / PATH
    control.parent.mkdir(parents=True)
    tree.mkdir(parents=True)
    git(tree, 'init', '--quiet', '--template=', '--object-format=sha1',
        '--separate-git-dir='+str(control), '.', end=end)
    (control/'shallow').write_text(pins.rev+'\n')
    actual = git(tree, 'index-pack', '--strict', str(incoming), end=end).decode().strip()
    need(actual == key, 'reconstructed index differs')
    for suffix in ('.pack', '.idx'):
        incoming.with_suffix(suffix).rename(control/'objects/pack'/('pack-'+key+suffix))
    git(tree, 'update-ref', 'HEAD', pins.rev, end=end)
    verified = project.verify_repository(control, pins, end)
    need(all(prior[k] == v for k,v in verified.items()), 'restored content differs')
    # Do not check out arbitrary payload sizes, even with a valid index.
    raw = git(tree, 'ls-tree', '-rlz', pins.rev, end=end)
    sizes = [int(entry.partition(b'\t')[0].split()[3]) for entry in raw.split(b'\0') if entry]
    need(sum(sizes) < 3*project.GiB and shutil.disk_usage(tree).free > sum(sizes)+project.GiB,
         'insufficient checkout capacity')
    git(tree, 'reset', '--hard', pins.rev, end=end)
    guard = Guard(min(180, int(left(end))), 1)
    check_git_root(guard, tree, root, pins.rev, pins.root)
    imported = verify_pinned_inventory(guard, root, {PATH:pins.rev}, payload_root=None,
                                       source_layout='sealed', max_git_bytes=0)
    need(imported == 0, 'unexpected loose import')
    print('RESTORE_PASS', pins.rev, pins.root, len(sizes), sum(sizes), 'LOOSE_IMPORT_BYTES', imported,
          flush=True)
    return tree


def run():
    need({name for _, name in socket.if_nameindex()} == {'lo'} and os.geteuid() != 0,
         'unprivileged offline job required')
    start = time.monotonic()
    tmp = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    tree = restore(tmp/'build-tools.zip', tmp/'android-input', start+240)
    ninja = (tree/'linux-x86/bin/ninja').resolve(strict=True)
    need(ninja.is_relative_to(tree) and ninja.is_file() and os.access(ninja, os.X_OK), 'invalid Ninja')
    print('NINJA', digest(ninja), subprocess.check_output([ninja,'--version'], text=True, timeout=10).strip(),
          flush=True)
    need(re.fullmatch(r'[/a-zA-Z0-9_.-]+', str(tmp)), 'invalid temp path')
    recipe = tmp/'guest.ninja'
    recipe.write_text(f'builddir = {tmp}\nrule guest\n'
                      '  command = python3 -I -B tools/andarium_execution.py guest\n'
                      'build guest-components: guest\ndefault guest-components\n')
    subprocess.run([ninja, '-j1', '-f', recipe], check=True, timeout=left(start+540))
    out = tmp/'verified-guest'
    files = sorted(out.glob('*.apk'))
    need([p.name for p in files] == ['TwoyiRedClipboard-unsigned.apk','TwoyiRedLauncher-unsigned.apk'],
         'guest output missing')
    (out/'SHA256SUMS').write_text(''.join(digest(p)+'  '+p.name+'\n' for p in files))
    print('NINJA_GUEST_BUILD_PASS', flush=True)


if __name__ == '__main__':
    run()
