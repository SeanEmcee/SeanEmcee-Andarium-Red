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


if __name__ == '__main__':
    inspect()
