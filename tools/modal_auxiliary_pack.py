"""Verify and stage a sealed auxiliary-source pack; no Modal calls.

The independent expected SHA-256 comes from the producing job, not the
cache. A cache hit is never a substitute for the original source verifiers.
"""
import argparse
import hashlib
from pathlib import Path
import re
import shutil
import subprocess

from modal_checkpoint_stage import stage_archive
from modal_auxiliary_materialize import PIN

CAP = 1024**3
ROOTS = ('auxiliary-mesa', 'auxiliary-accessibility')


def seal(path):
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= CAP:
        raise ValueError('auxiliary pack size or type invalid')
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def verify(stage, kernarium):
    if subprocess.check_output(['git','-C',str(kernarium),'rev-parse','HEAD'],text=True).strip() != PIN:
        raise ValueError('vendor pin mismatch')
    android = kernarium / 'android/lineage-24'
    for root, script in ((ROOTS[0], 'verify-mesa-venus-source.py'),
                         (ROOTS[1], 'verify-accessibility-source.py')):
        subprocess.run(['python3','-B',str(android/'tools'/script),
                        '--android-root',str(android),'--aosp-source',str(stage/root)],
                       check=True, timeout=120)


def restore(archive, parent, kernarium, expected):
    if not re.fullmatch(r'[0-9a-f]{64}', expected) or seal(archive) != expected:
        raise ValueError('auxiliary pack independent seal mismatch')
    if shutil.disk_usage(parent).free < 4*CAP:
        raise ValueError('insufficient local restore space')
    stage = stage_archive(archive, parent, roots=ROOTS, max_bytes=CAP,
                          max_entries=300000, check=lambda p: verify(p, kernarium))
    print('AUXILIARY_PACK_SEAL=' + expected, flush=True)
    print('AUXILIARY_PACK_BYTES=' + str(archive.stat().st_size), flush=True)
    print('AUXILIARY_PACK_ORIGINAL_VERIFIERS_PASS', flush=True)
    return stage


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--archive', required=True, type=Path)
    p.add_argument('--parent', required=True, type=Path)
    p.add_argument('--kernarium', required=True, type=Path)
    p.add_argument('--seal', required=True)
    a = p.parse_args()
    restore(a.archive, a.parent, a.kernarium.resolve(strict=True), a.seal)
