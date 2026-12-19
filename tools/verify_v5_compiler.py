"""Check the sealed guest with the two real local producer repositories.

No SDK, mounts, network, fixture builds or Android launch. The shell syntax
and original Git identity checks do not constitute a full compilation.
"""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from andarium_v5_stage import compiler_bundle, COMPILER_INDEX, VERIFY

CHECK = """
import hashlib, subprocess, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import modal_v5_compile as c
from modal_compact_topology import reject_nested
from modal_changed_layer import readonly_mount, run
from modal_companion_sources import stage_retained
red, k = (Path(p).resolve(strict=True) for p in sys.argv[2:])
script = c.derive(red, k, c.Guard(60, 1)).encode()
subprocess.run(['bash', '-n'], input=script, check=True, timeout=10)
seal = hashlib.sha256(script).hexdigest()
if seal != '67984eabb73d646fa9231457fa20cd65f2184277215fc7951b854b4c79f83957':
    raise ValueError('derivative changed')
print('VERIFIED_PREPARED_COMPILER_SCRIPT', seal)
"""


def check(red, kernarium):
    files, names, hashes = compiler_bundle(Path(__file__).parent)
    index = json.dumps([(k, len(files[k]), hashes[k]) for k in names], separators=(',', ':'))
    payload = b''.join(files[n] for n in names)
    python = [sys.executable, '-I', '-B', '-S', '-c']
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        (root / '.v5-source').write_bytes(payload)
        result = subprocess.check_output(python + [VERIFY, str(root), index,
                                         hashlib.sha256(payload).hexdigest()], text=True, timeout=15)
        if result.split() != ['STAGED', COMPILER_INDEX] or {p.name for p in root.iterdir()} != set(names):
            raise ValueError('independent source verification failed')
        subprocess.run(python + [CHECK, str(root), red, kernarium], timeout=90, check=True)
    print('VERIFIED_TOOLS', len(names), len(payload), COMPILER_INDEX)


if __name__ == '__main__':
    check(*sys.argv[1:])
