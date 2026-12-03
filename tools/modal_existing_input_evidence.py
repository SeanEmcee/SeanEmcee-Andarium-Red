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

def inspect():
    import modal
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
        try:
            entries = list(vol.listdir(path, recursive=False))
        except FileNotFoundError:
            entries = []
        # A directory or non-exact result does not count as a file receipt.
        exact = [e for e in entries if e.path.lstrip("/") == path]
        print(label + "_METADATA_PRESENT=" + str(len(exact) == 1).upper(), flush=True)
    print("FULL_LIVE_SOURCE_PROJECT_RECHECK=UNVERIFIED")
    print("NO_VOLUME_WRITES; NO_NEW_MODAL_ALLOCATION")

if __name__ == "__main__":
    if sys.argv[1:] == ["--inspect"]:
        inspect()
    else:
        raise SystemExit("read-only metadata inspection only")
