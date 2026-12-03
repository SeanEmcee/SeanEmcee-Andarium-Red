"""Materialize only the reviewed auxiliary source checkouts in a fresh workspace.

This does not prepare Android, create a producer checkpoint, or modify the
original vendor preparer. The derived temporary sibling executes the exact
pinned upstream auxiliary materialization blocks and verifiers. It never
runs Repo init/sync, LFS checkout or AOSP patch application. No Modal calls.
"""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile

PIN = 'fbe12ee72d195f0241c4fc24090a98b259026604'
BLOB = '3bd188d89b13faf2cdc2d0c341bdcd2630d5c9d6'
REL = 'android/lineage-24/build/prepare-sources.sh'


def split_once(text, anchor):
    if text.count(anchor) != 1:
        raise ValueError('unexpected upstream source anchor')
    return text.split(anchor, 1)


def materializer(kernarium, workspace, kind):
    if kind not in ('mesa', 'accessibility'):
        raise ValueError('invalid source group')
    if not kernarium.is_absolute() or not workspace.is_absolute():
        raise ValueError('absolute paths required')
    kernarium = kernarium.resolve(strict=True)
    if subprocess.check_output(['git', '-C', str(kernarium), 'rev-parse', 'HEAD'], text=True).strip() != PIN:
        raise ValueError('Kernarium revision mismatch')
    original = kernarium / REL
    raw = subprocess.check_output(['git', '-C', str(kernarium), 'show', 'HEAD:' + REL])
    object_id = hashlib.sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest()
    if object_id != BLOB or original.is_symlink() or original.read_bytes() != raw:
        raise ValueError('original preparer mismatch')
    script = raw.decode('utf-8')
    prefix, _ = split_once(script, 'while [ "$#" -gt 0 ]; do')
    _, calls = split_once(script, '\nmaterialize_pinned "Mesa Venus" ')
    calls = 'materialize_pinned "Mesa Venus" ' + calls
    calls, _ = split_once(calls, '\n"$SCRIPT_DIR/preflight.sh"')
    mesa, accessibility = split_once(calls, '\n# TalkBack and eSpeak NG')
    accessibility = '# TalkBack and eSpeak NG' + accessibility
    # Workspace is always fresh; this must never target the preserved AOSP.
    workspace.mkdir(mode=0o700, parents=False, exist_ok=False)
    (workspace / '.repo').mkdir()
    wrapper = prefix + '''
[ "$#" -eq 1 ] || fail "expected one fresh auxiliary workspace"
AOSP_SOURCE=$1
absolute_path "auxiliary workspace" "$AOSP_SOURCE"
[ -d "$AOSP_SOURCE/.repo" ] || fail "auxiliary workspace absent"
[ "$(uname -s)" = Linux ] && [ "$(uname -m)" = x86_64 ] || fail "wrong host"
. "$AOSP_METADATA"
. "$MESA_VENUS_METADATA"
. "$ACCESSIBILITY_METADATA"
"$MESA_VENUS_VERIFIER" --android-root "$ROOT_DIR/android/lineage-24"
"$ACCESSIBILITY_VERIFIER" --android-root "$ROOT_DIR/android/lineage-24"
''' + (mesa if kind == 'mesa' else accessibility) + '\n'
    if kind == 'mesa':
        wrapper += 'verify_mesa_venus\n'
    else:
        wrapper += '"$ACCESSIBILITY_VERIFIER" --android-root "$ROOT_DIR/android/lineage-24" --aosp-source "$AOSP_SOURCE"\n'
    print('AUXILIARY_ORIGINAL_PREPARER_BLOB=' + object_id, flush=True)
    print('AUXILIARY_DERIVED_SCRIPT_SHA256=' + hashlib.sha256(wrapper.encode()).hexdigest(), flush=True)
    env = os.environ.copy()
    env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL='/dev/null',
               GIT_TERMINAL_PROMPT='0', GIT_AUTHOR_NAME='Andarium source verification',
               GIT_AUTHOR_EMAIL='andarium@localhost.invalid',
               GIT_COMMITTER_NAME='Andarium source verification',
               GIT_COMMITTER_EMAIL='andarium@localhost.invalid')
    # Same temporary sibling strategy as the existing source-preparer driver.
    with tempfile.NamedTemporaryFile(mode='w', dir=original.parent, prefix='.auxiliary-', suffix='.sh', delete=False) as f:
        f.write(wrapper)
        derived = Path(f.name)
    try:
        subprocess.run(['sh', '-n', str(derived)], check=True)
        subprocess.run(['sh', str(derived), str(workspace)], env=env, check=True, timeout=300)
    finally:
        derived.unlink()
    if original.read_bytes() != raw:
        raise ValueError('original preparer changed')
    size = subprocess.check_output(['du', '-sb', str(workspace)], text=True).split()[0]
    print('AUXILIARY_MATERIALIZED_BYTES=' + size, flush=True)
    print('AUXILIARY_' + kind.upper() + '_ACTUAL_ORIGINAL_VERIFIER_PASS', flush=True)
    print('NO_FULL_ANDROID_PREPARATION; NO_MODAL_ALLOCATION; NO_REMOTE_CACHE_WRITE', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--kernarium', type=Path, required=True)
    parser.add_argument('--workspace', type=Path, required=True)
    parser.add_argument('--kind', choices=('mesa', 'accessibility'), required=True)
    args = parser.parse_args()
    materializer(args.kernarium, args.workspace, args.kind)
