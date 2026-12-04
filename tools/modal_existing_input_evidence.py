"""Read-only verification of existing source metadata, not a full restore."""
import hashlib
import json
from pathlib import PurePosixPath
import re
import sys
import xml.etree.ElementTree as ET

MANIFEST = "AndariumRed/.build/Kernarium/android/lineage-24/metadata/base-manifest.xml"
MANIFEST_SHA = "23b230a34a672b664c6f7e7d1d69b3aa503339acc2330471a4bcf2be3020c6dc"
SNAPSHOT = "im-01M83T5HTZS15J4ARK4DE1JYMA"
SAMPLE = "8731e6760935ad5289fd64c37d28155a0fa289e3"
CAP = 2 * 1024**2

def read_bounded(volume, path, limit):
    payload = bytearray()
    for block in volume.read_file(path):
        if not isinstance(block, bytes) or len(payload) + len(block) > limit:
            raise ValueError("volume metadata exceeds bound")
        payload.extend(block)
    if not payload:
        raise ValueError("empty metadata")
    return bytes(payload)

def pins(raw):
    if hashlib.sha256(raw).hexdigest() != MANIFEST_SHA:
        raise ValueError("original manifest digest mismatch")
    if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():
        raise ValueError("unsupported XML declaration")
    result = {}
    for project in ET.fromstring(raw).iter("project"):
        path = project.get("path") or project.get("name")
        revision = project.get("revision", "")
        if not path or any(part in ("", ".", "..") for part in path.split("/")) or PurePosixPath(path).is_absolute() or path in result or not re.fullmatch(r"[0-9a-f]{40}", revision):
            raise ValueError("invalid pinned project entry")
        result[path] = revision
    if len(result) != 1239 or result.get("external/zlib") != SAMPLE:
        raise ValueError("manifest count or reference sample differs")
    return result

def exact_path_present(volume, path, missing_error):
    try:
        entries = volume.iterdir(path, recursive=False)
        count = 0
        for entry in entries:
            if entry.path.lstrip('/') == path:
                count += 1
        return count == 1
    except (FileNotFoundError, missing_error):
        return False


def inspect():
    import modal
    from modal.exception import NotFoundError
    workspace = modal.Workspace.from_context()
    workspace.hydrate()
    if workspace.name != "seanemcee":
        raise ValueError("workspace mismatch")
    vol = modal.Volume.from_name("andarium-red-cache", environment_name="main", create_if_missing=False)
    manifest = read_bounded(vol, MANIFEST, CAP)
    expected = pins(manifest)
    print("LIVE_VOLUME_MANIFEST_SHA256=" + hashlib.sha256(manifest).hexdigest(), flush=True)
    print("LIVE_VOLUME_MANIFEST_PIN_COUNT=" + str(len(expected)), flush=True)
    created = json.loads(read_bounded(vol, "andarium-snapshot/snapshot_created.json", 4096))
    verified = json.loads(read_bounded(vol, "andarium-snapshot/snapshot_verified.json", 4096))
    if created.get("image_id") != SNAPSHOT or verified.get("image_id") != SNAPSHOT or verified.get("manifest_projects_verified_before_snapshot") != len(expected) or verified.get("restore_sample_verified") != "external/zlib":
        raise ValueError("snapshot historical evidence mismatch")
    print("LIVE_VOLUME_HISTORICAL_SNAPSHOT_RECEIPT_MATCH", flush=True)
    for label, path in (
        ("SOURCE_REPO_MANIFEST", "aosp17/.repo/manifest.xml"),
        ("PREPARED_SOURCE_MARKER", "aosp17/.andarium-red-source-checkpoint.json"),
        ("NINJA_LOG", "aosp17/out/andarium-red-userdebug/.ninja_log"),
        ("KERNARIUM_HEAD", "AndariumRed/.build/Kernarium/.git/HEAD"),
    ):
        present = exact_path_present(vol, path, NotFoundError)
        print(label + "_METADATA_PRESENT=" + str(present).upper(), flush=True)
        if label == "SOURCE_REPO_MANIFEST" and not present:
            raise ValueError("required source repo manifest missing")
        if label == "PREPARED_SOURCE_MARKER" and not present:
            print("PREPARED_SOURCE_STATUS=MARKER_ABSENT; NO_COMPILE_ADMISSION", flush=True)
    # Exact paths from the immutable Kernarium preparer and source-only preflight.
    # Presence is not commit/tree verification or LFS materialization proof.
    for label, path in (
        ("MESA_VENUS", "external/mesa3d-venus/.git/HEAD"),
        ("TALKBACK", "external/talkback/.git/HEAD"),
        ("ESPEAK_NG", "external/espeak-ng/.git/HEAD"),
        ("LIBSONIC", "external/espeak-ng/sonic/.git/HEAD"),
        ("JAVA21", "prebuilts/jdk/jdk21/linux-x86/bin/java"),
        ("NINJA", "prebuilts/build-tools/linux-x86/bin/ninja"),
        ("REPO_PIN_MANIFEST", ".repo/local_manifests/pin.xml"),
    ):
        present = exact_path_present(vol, "aosp17/" + path, NotFoundError)
        print("AUX_" + label + "_METADATA_PRESENT=" + str(present).upper(), flush=True)
    print("AUXILIARY_SOURCE_AND_LFS_INTEGRITY=UNVERIFIED")
    print("FULL_LIVE_SOURCE_PROJECT_RECHECK=UNVERIFIED")
    print("NO_VOLUME_WRITES; NO_NEW_MODAL_ALLOCATION")

# Exact upstream HEAD pointer identities; these four are known inputs, not
# an exhaustive LFS inventory. No large provider payload is downloaded here.
WEBVIEW = {
    'arm': ('472d0ac3cf8e78982807bedd20279a537d6cdf68','0dc261c3f37e9ac16a4f593ef316a097fc59815bb2082a8e38c519647bbcb3cc',98126751),
    'arm64': ('5de662a4d42b57a2efe4114e499d38fa3ce41f9d','1d2f61832b2596b0046cb82cf3634609ea866098d097a83fac27c35272ac726a',260835655),
    'x86': ('63a11af88b3c3ef7daa95f5d059740b354df9f2b','57430359ec0ca504f8fcf33b8f5b32cca51085ae2c63e0b50dea3c5ff6d8510e',157109134),
    'x86_64': ('a71893ba05acc77405e46262d458b47ab2b11e54','a98312a1427ca5c029e30009cc4a002e90affe9370e42b7f93a88ee6425c1278',358908264),
}


def inspect_retained_dependencies():
    import importlib.metadata
    import inspect as signatures
    import modal
    from modal.exception import NotFoundError
    if importlib.metadata.version('modal')!='1.6.4':
        raise ValueError('SDK version drift')
    workspace=modal.Workspace.from_context()
    workspace.hydrate()
    if workspace.name!='seanemcee':
        raise ValueError('workspace mismatch')
    vol=modal.Volume.from_name('andarium-red-cache',environment_name='main',create_if_missing=False)
    expected=pins(read_bounded(vol,MANIFEST,CAP))
    created=json.loads(read_bounded(vol,'andarium-snapshot/snapshot_created.json',4096))
    receipt=json.loads(read_bounded(vol,'andarium-snapshot/snapshot_verified.json',4096))
    if created.get('image_id')!=SNAPSHOT or receipt.get('image_id')!=SNAPSHOT or receipt.get('manifest_projects_verified_before_snapshot')!=1239:
        raise ValueError('base snapshot receipt mismatch')
    # Image.hydrate() is unsupported in this pinned SDK. from_id alone
    # constructs a handle, not a live existence or remount verification.
    # Preserve and authenticate the original receipt without allocating.
    if receipt.get('restore_sample_verified')!='external/zlib':
        raise ValueError('historical restore receipt mismatch')
    print('ORIGINAL_SNAPSHOT_HISTORICAL_RECEIPT_MATCH='+SNAPSHOT,flush=True)
    print('CURRENT_SNAPSHOT_REMOUNT_NOT_TESTED; NO_IMAGE_HYDRATION_OR_BUILD',flush=True)
    mount_method=getattr(modal.Volume,'with_mount_options',None)
    mount_args=signatures.signature(mount_method).parameters if callable(mount_method) else {}
    mount_supported={'read_only','sub_path'}.issubset(mount_args)
    print('PINNED_SDK_READ_ONLY_SCOPED_MOUNT_SUPPORTED='+str(mount_supported).upper(),flush=True)
    # Scope capability and retained file availability are independent.
    # Continue the read-only inventory even if a future mount is blocked.
    def entry(path):
        try:
            count=0
            found=None
            for row in vol.iterdir(path,recursive=False):
                count+=1
                if count>64:
                    raise ValueError('exact retained input enumeration exceeded bound')
                if row.path.lstrip('/')==path:
                    if found is not None:
                        raise ValueError('duplicate retained input entry')
                    if type(row.size) is not int or row.size<0:
                        raise ValueError('invalid retained input size')
                    found=(row.type.name,row.size)
            return found
        except (NotFoundError,FileNotFoundError):
            return None
    total=0
    candidates=0
    for arch,(rev,oid,size) in WEBVIEW.items():
        path='external/chromium-webview/prebuilt/'+arch
        if expected.get(path)!=rev:
            raise ValueError('independent WebView manifest revision mismatch')
        suffix='/lfs/objects/'+oid[:2]+'/'+oid[2:4]+'/'+oid
        checks={
            'worktree':'aosp17/'+path+'/webview.apk',
            'project_lfs':'aosp17/.repo/projects/'+path+'.git'+suffix,
            'project_object_lfs':'aosp17/.repo/project-objects/LineageOS/android_external_chromium-webview_prebuilt_'+arch+'.git'+suffix,
        }
        eligible=False
        for label,name in checks.items():
            item=entry(name)
            state='ABSENT' if item is None else 'PRESENT_WRONG_TYPE_OR_SIZE'
            if item==('FILE',size):
                state='EXACT_SIZE_CANDIDATE_CONTENT_NOT_VERIFIED'
                eligible=True
            elif label=='worktree' and item is not None and item[0]=='FILE' and 0<item[1]<=1024:
                raw=read_bounded(vol,name,1024)
                canonical=('version https://git-lfs.github.com/spec/v1\noid sha256:'+oid+'\nsize '+str(size)+'\n').encode()
                state='EXACT_UNRESOLVED_POINTER' if raw==canonical else 'SMALL_NONMATCHING_FILE'
            print('RETAINED_LFS_INPUT='+json.dumps({'arch':arch,'location':label,'state':state,'listed_bytes':item[1] if item else None,'expected_bytes':size},sort_keys=True),flush=True)
        total+=size
        candidates+=int(eligible)
    print('KNOWN_WEBVIEW_INPUT_BYTES='+str(total),flush=True)
    print('KNOWN_WEBVIEW_EXACT_SIZE_CANDIDATES='+str(candidates),flush=True)
    print('NO_LARGE_PAYLOAD_READ; NO_CONTENT_ADMISSION; NO_ALLOCATION_OR_PROVIDER_WRITES',flush=True)
    if not mount_supported:
        raise ValueError('pinned SDK read-only scoped mount unavailable; inventory recorded but launch blocked')


def selftest():
    from types import SimpleNamespace
    from modal.exception import NotFoundError
    class VolumeFixture:
        def __init__(self, entries=(), error=None):
            self.entries, self.error = entries, error
        def iterdir(self, path, recursive=False):
            assert not recursive
            if self.error is not None:
                raise self.error
            yield from self.entries
    path = "aosp17/.andarium-red-source-checkpoint.json"
    assert exact_path_present(VolumeFixture([SimpleNamespace(path="/"+path)]), path, NotFoundError)
    assert not exact_path_present(VolumeFixture(error=NotFoundError("path absent")), path, NotFoundError)
    assert not exact_path_present(VolumeFixture(error=FileNotFoundError(path)), path, NotFoundError)
    assert not exact_path_present(VolumeFixture([SimpleNamespace(path=path+".old")]), path, NotFoundError)
    assert not exact_path_present(VolumeFixture(), path, NotFoundError)
    try:
        exact_path_present(VolumeFixture(error=PermissionError("denied")), path, NotFoundError)
    except PermissionError:
        pass
    else:
        raise AssertionError("permission error incorrectly treated as missing")
    print("PASS: 6 exact path metadata cases including actual SDK NotFoundError; no provider calls")


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        selftest()
    elif sys.argv[1:] == ["--inspect"]:
        inspect()
    elif sys.argv[1:] == ['--retained-dependencies']:
        inspect_retained_dependencies()
    else:
        raise SystemExit("read-only metadata inspection only")
