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
    else:
        raise SystemExit("read-only metadata inspection only")
