"""Read-only retained source-pack and original transfer evidence.

Never enumerate the multi-million-file AOSP tree, download an archive,
allocate compute, or write provider state. Metadata is not a source seal.
"""
import hashlib
import importlib.metadata
import json
import re
from datetime import datetime

from modal_existing_input_evidence import CAP, MANIFEST, SNAPSHOT, pins, read_bounded


def inspect():
    import modal
    from modal.exception import NotFoundError

    if importlib.metadata.version('modal') != '1.6.4':
        raise ValueError('SDK version drift')
    workspace = modal.Workspace.from_context()
    workspace.hydrate()
    if workspace.name != 'seanemcee':
        raise ValueError('workspace mismatch')
    vol = modal.Volume.from_name('andarium-red-cache', environment_name='main',
                                 create_if_missing=False)
    pins(read_bounded(vol, MANIFEST, CAP))
    receipt = json.loads(read_bounded(vol, 'andarium-snapshot/snapshot_verified.json', 4096))
    if receipt.get('image_id') != SNAPSHOT or receipt.get('manifest_projects_verified_before_snapshot') != 1239:
        raise ValueError('snapshot receipt mismatch')
    root = 'android17-source-packs'
    rows = {}
    try:
        for entry in vol.iterdir(root, recursive=True):
            path = entry.path.lstrip('/')
            kind = entry.type.name
            if path == root and kind == 'DIRECTORY':
                continue
            if (not path.startswith(root + '/') or len(path) > 512 or
                any(p in ('', '.', '..') for p in path.split('/')) or
                not re.fullmatch(r'[A-Za-z0-9_./+-]+', path) or path in rows or
                len(rows) >= 1024):
                raise ValueError('source pack inventory outside bounded scope')
            if kind not in ('FILE', 'DIRECTORY', 'SYMLINK') or type(entry.size) is not int or entry.size < 0:
                raise ValueError('unexpected source pack metadata')
            rows[path] = (kind, entry.size)
    except (NotFoundError, FileNotFoundError):
        if rows:
            raise
        print('RETAINED_PACK_DIRECTORY_ABSENT', flush=True)
    total = 0
    for path, (kind, size) in sorted(rows.items()):
        if kind == 'FILE':
            total += size
        print('RETAINED_PACK_ENTRY=' + json.dumps({'path':path,'type':kind,'bytes':size},sort_keys=True),flush=True)
    print('RETAINED_PACK_LISTED_ENTRIES=' + str(len(rows)),flush=True)
    print('RETAINED_PACK_LOGICAL_FILE_BYTES=' + str(total),flush=True)
    try:
        raw = read_bounded(vol, 'andarium-snapshot/transfer.log', 2*1024**2)
    except (NotFoundError, FileNotFoundError):
        print('HISTORICAL_TRANSFER_LOG_ABSENT',flush=True)
    else:
        log = raw.decode('utf-8', errors='strict')
        print('HISTORICAL_TRANSFER_LOG_SHA256=' + hashlib.sha256(raw).hexdigest(),flush=True)
        metrics = {}
        for key, label in (('TOTAL_FILE_BYTES','Total file size'),
                           ('TRANSFERRED_FILE_BYTES','Total transferred file size'),
                           ('SENT_BYTES','Total bytes sent'),('RECEIVED_BYTES','Total bytes received')):
            matches = re.findall(r'^'+re.escape(label)+r': ([0-9][0-9,]*)[ \t]*bytes[ \t]*$', log, re.M)
            if len(matches) == 1:
                metrics[key] = int(matches[0].replace(',',''))
                print('HISTORICAL_'+key+'='+str(metrics[key]),flush=True)
        times = {}
        for label in ('SOURCE_COPY_STARTED','SOURCE_COPY_COMPLETE','SOURCE_COPY_AND_PINS_VERIFIED'):
            matches = re.findall(r'^'+label+r' ([A-Za-z0-9 :+-]{1,80})$',log,re.M)
            if len(matches)==1:
                for fmt in ('%a %b %d %H:%M:%S UTC %Y','%a %b %d %H:%M:%S %Y','%a %b %d %I:%M:%S %p UTC %Y'):
                    try:
                        parsed = datetime.strptime(matches[0],fmt)
                    except ValueError:
                        continue
                    times[label]=parsed
                    print('HISTORICAL_'+label+'='+parsed.isoformat()+'Z',flush=True)
                    break
        if 'SOURCE_COPY_STARTED' in times and 'SOURCE_COPY_COMPLETE' in times:
            seconds = int((times['SOURCE_COPY_COMPLETE']-times['SOURCE_COPY_STARTED']).total_seconds())
            if seconds > 0:
                print('HISTORICAL_COPY_SECONDS='+str(seconds),flush=True)
                if 'TRANSFERRED_FILE_BYTES' in metrics:
                    print('HISTORICAL_COPY_AVERAGE_BPS='+str(metrics['TRANSFERRED_FILE_BYTES']//seconds),flush=True)
        print('HISTORICAL_METRICS_NOT_A_CURRENT_THROUGHPUT_GUARANTEE',flush=True)
    print('PACK_INTEGRITY_AND_OFFLINE_COMPLETENESS_UNVERIFIED; NO_ALLOCATION_OR_WRITES',flush=True)


def inspect_manifest():
    """Read the exact small retained receipt; never trust it as independent proof."""
    import modal
    if importlib.metadata.version('modal') != '1.6.4':
        raise ValueError('SDK version drift')
    workspace = modal.Workspace.from_context()
    workspace.hydrate()
    if workspace.name != 'seanemcee':
        raise ValueError('workspace mismatch')
    vol = modal.Volume.from_name('andarium-red-cache', environment_name='main',
                                 create_if_missing=False)
    expected = pins(read_bounded(vol, MANIFEST, CAP))
    receipt = json.loads(read_bounded(vol, 'andarium-snapshot/snapshot_verified.json', 4096))
    if receipt.get('image_id') != SNAPSHOT or receipt.get('manifest_projects_verified_before_snapshot') != 1239:
        raise ValueError('snapshot receipt mismatch')
    raw = read_bounded(vol, 'android17-source-packs/pack-003.json', 1002)
    if len(raw) != 1002:
        raise ValueError('retained manifest size drift')
    print('PACK003_METADATA_SHA256='+hashlib.sha256(raw).hexdigest(), flush=True)
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('duplicate receipt field')
            result[key] = value
        return result
    obj = json.loads(raw, object_pairs_hook=unique)
    if not isinstance(obj, dict):
        raise ValueError('unexpected receipt root')

    # This receipt is not an independent archive seal. The immutable upstream
    # base manifest, however, independently authenticates each declared pin.
    if hashlib.sha256(raw).hexdigest() != 'eba324fe97719bb70759fe6b4bb3d78396347739f02b5595838cd206a1856336':
        raise ValueError('retained metadata changed since authenticated read')
    if (obj.get('schema') != 1 or obj.get('archive') != 'pack-003.tar.zst' or
        obj.get('manifest_sha256') != '23b230a34a672b664c6f7e7d1d69b3aa503339acc2330471a4bcf2be3020c6dc' or
        obj.get('sha256') != '8f1be972bd5085486e807141976b0b005d1bd900616f40ee431961d105b64f53'):
        raise ValueError('retained receipt identity mismatch')
    projects = obj.get('projects')
    if not isinstance(projects, dict) or not 0 < len(projects) <= 1239:
        raise ValueError('invalid project map')
    matches, mismatches = 0, 0
    for path, rev in sorted(projects.items()):
        if (not isinstance(path,str) or len(path)>256 or
            not re.fullmatch(r'[A-Za-z0-9_./+-]+',path) or
            any(p in ('','.','..') for p in path.split('/')) or
            not isinstance(rev,str) or not re.fullmatch(r'[0-9a-f]{40}',rev)):
            raise ValueError('invalid project path or commit')
        match = expected.get(path) == rev
        # Only reveal verified manifest project paths. Unknown paths are not
        # trusted or exposed; hash them for deterministic diagnostic identity.
        print('PACK003_PROJECT_RECONCILIATION='+json.dumps({
            'path':path if path in expected else None,
            'path_sha256':hashlib.sha256(path.encode()).hexdigest(),
            'declared_commit':rev, 'pinned_commit':expected.get(path),
            'match':match},sort_keys=True),flush=True)
        if match:
            matches += 1
        else:
            mismatches += 1
    print('PACK003_PROJECTS_MATCHED='+str(matches),flush=True)
    print('PACK003_PROJECTS_MISMATCHED='+str(mismatches),flush=True)
    if mismatches:
        raise ValueError('pack-003 declared project identities disagree with independent pinned manifest')
    print('PACK003_DECLARED_PROJECT_IDENTITIES_MATCH_INDEPENDENT_MANIFEST; ARCHIVE_BYTES_NOT_VERIFIED',flush=True)

    # Print only schema and recognized integrity, size and project-path fields.
    # Never emit raw arbitrary receipt text, credentials or endpoints.
    def walk(value, path=()):
        if len(path)>8:
            raise ValueError('receipt nesting exceeds bound')
        if isinstance(value, dict):
            for key, item in sorted(value.items()):
                if not isinstance(key,str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}',key):
                    print('PACK003_UNRECOGNIZED_FIELD_NAME',flush=True)
                    continue
                walk(item,path+(key,))
        elif isinstance(value, list):
            for index,item in enumerate(value):
                walk(item,path+(str(index),))
        else:
            key='/'.join(path)
            label=next((p.lower() for p in reversed(path) if not p.isdecimal()), '')
            result={'field':key,'type':type(value).__name__}
            if type(value) is int and 0<=value<=1024**4:
                result['value']=value
            elif isinstance(value,str):
                if ('sha256' in label or 'digest' in label or 'hash' in label) and re.fullmatch(r'(?:sha256:)?[0-9a-f]{64}',value):
                    result['declared_digest']=value
                elif ('commit' in label or 'revision' in label or 'tree' in label) and re.fullmatch(r'[0-9a-f]{40}',value):
                    result['declared_git_identity']=value
                elif (label in ('path','paths','projects','project','root','roots','files','archive','filename','name','entries','pack','members','directories','includes')
                    and len(value)<=256 and re.fullmatch(r'[A-Za-z0-9_./+-]+',value)
                    and not any(p in ('','.','..') for p in value.split('/'))
                    and (value.startswith(('external/','prebuilts/','frameworks/','packages/','vendor/','device/','hardware/','.repo/','system/','build/','android17-source-packs/','pack-','repo-control'))
                         or value in ('aosp17','.repo','external','prebuilts','frameworks','packages','vendor','device','hardware','system','build'))):
                    result['declared_path']=value
            print('PACK003_RECEIPT_FIELD='+json.dumps(result,sort_keys=True),flush=True)
    walk(obj)
    print('PACK003_RECEIPT_READ_COMPLETE; INDEPENDENT_PRODUCER_SEAL_AND_CONTENTS_UNVERIFIED',flush=True)
    print('NO_ARCHIVE_TRANSFER; NO_ALLOCATION_OR_WRITES',flush=True)



if __name__ == '__main__':
    import sys
    if sys.argv[1:] == ['--pack-manifest']:
        inspect_manifest()
    elif not sys.argv[1:]:
        inspect()
    else:
        raise SystemExit('read-only inventory or --pack-manifest')
