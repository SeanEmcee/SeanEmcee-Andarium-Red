"""Guest-only, bounded read-only provider mount probe. No producer or publication."""
import json
import os
from pathlib import Path
import subprocess
from time import monotonic

from modal_changed_layer import readonly_mount, remaining, run, real_directory, nonoverlap
from modal_existing_input_evidence import MANIFEST, CAP, pins, SAMPLE
from modal_offline_repo import read_bounded_file
from modal_clean_host_root import PREFIX as ROOT_PREFIX
from modal_retained_prepare import ROOT as DEPS_PREFIX
from modal_companion_sources import PINS as COMPANION_PINS

VOLUME=Path('/andarium-volume')
BASE=Path('/base-source')
LOCAL=Path('/andarium-readonly-probe')
DONORS=(ROOT_PREFIX.rstrip('/'),DEPS_PREFIX.rstrip('/'),'aosp17',
        *(row[0] for row in COMPANION_PINS.values()))

def probe_views(volume,base,local,donors,end):
    """No writes through any donor or snapshot alias, even for testing."""
    nonoverlap(volume,base,local)
    real_directory(local)
    original=readonly_mount(volume)
    paths=[volume/name for name in donors]
    nonoverlap(*paths)
    for p in paths:
        real_directory(p)
        if not os.statvfs(p).f_flag & os.ST_RDONLY:
            raise ValueError('retained donor is not read-only')
    real_directory(base)
    live=[]
    ids=[]
    try:
        for index,src in enumerate(paths+[base]):
            target=local/('view-'+str(index))
            target.mkdir(mode=0o700,exist_ok=False)
            run(end,'mount','--bind',str(src),str(target))
            live.append(target)
            run(end,'mount','-o','remount,bind,ro,nodev,nosuid',str(target))
            mid=readonly_mount(target)[0]
            if not os.path.samefile(src,target):
                raise ValueError('read-only bind identity mismatch')
            ids.append(mid)
        if len(set([original[0],*ids]))!=len(ids)+1:
            raise ValueError('mount identities not distinct')
        if readonly_mount(volume)!=original:
            raise ValueError('provider effective mount changed')
        for index,(src,dst) in enumerate(zip(paths+[base],live)):
            if readonly_mount(dst)[0]!=ids[index] or not os.path.samefile(src,dst):
                raise ValueError('read-only view changed')
        # Actual private kernel mount/net/PID namespace, no external connection.
        run(end,'unshare','--mount','--net','--pid','--fork','--kill-child=SIGKILL',
            '--propagation','private','/bin/true')
        return {'effective_readonly':True,'donor_views':len(paths),'snapshot_view':True,
                'private_namespace':True}
    finally:
        for target in reversed(live):
            run(end,'umount',str(target))

def main(seconds):
    if type(seconds) is not int or not 0<seconds<=180:
        raise ValueError('explicit probe deadline required')
    end=monotonic()+seconds
    if os.geteuid()!=0 or os.uname().machine!='x86_64':
        raise ValueError('expected exclusive x86_64 root guest')
    readonly_mount(VOLUME)
    # Bounded existing metadata, no full-tree walk or source checkout.
    if len(pins(read_bounded_file(VOLUME/MANIFEST,CAP)))!=1239:
        raise ValueError('pinned manifest mismatch')
    if not (BASE/'.repo/manifest.xml').is_file():
        raise ValueError('pinned snapshot mount missing')
    sample=subprocess.check_output(['git','-C',str(BASE/'external/zlib'),'rev-parse','HEAD'],
        env={'PATH':'/usr/bin:/bin','GIT_OPTIONAL_LOCKS':'0','GIT_CONFIG_NOSYSTEM':'1','HOME':'/nonexistent'},
        timeout=min(20,remaining(end))).decode().strip()
    if sample!=SAMPLE:
        raise ValueError('snapshot sample pin mismatch')
    LOCAL.mkdir(mode=0o700,exist_ok=False)
    data=probe_views(VOLUME,BASE,LOCAL,DONORS,end)
    remaining(end)
    print('READ_ONLY_RUNTIME_PROBE='+json.dumps(data|{'sample_verified':True,'manifest_projects':1239},
          sort_keys=True,separators=(',',':')),flush=True)

if __name__=='__main__':
    import sys
    if len(sys.argv)!=2 or not sys.argv[1].isdigit():
        raise SystemExit('bounded guest-only probe required')
    main(int(sys.argv[1]))
