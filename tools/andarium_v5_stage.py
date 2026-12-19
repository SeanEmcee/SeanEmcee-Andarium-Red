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
    index = json.dumps([(k, len(files[k]), hashes[k]) for k in NAMES], separators=(',', ':'))
    payload = b''.join(files[k] for k in NAMES)
    if len(NAMES) != 29 or len(payload) > SOURCE_CAP or len(index) > 8192:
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
