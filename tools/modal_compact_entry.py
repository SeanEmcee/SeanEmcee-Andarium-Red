"""Guest-only entry for exact compact request; no automatic launch."""
import hashlib
import os
from pathlib import Path
import sys

def main(args):
    if len(args)!=2 or len(args[0].encode())>16384 or hashlib.sha256(args[0].encode()).hexdigest()!=args[1]:
        raise ValueError('bounded compact request required')
    from modal_compact_execution import checked_request
    from modal_compact_runtime import VOLUME_MOUNT
    from modal_compact_topology import mount_identity
    from modal_compact_guest import run_guest
    from modal_dependency_ingress import encode
    volume=Path(VOLUME_MOUNT)
    mount_identity(volume,readonly=False,provider_root=True)
    plan,budget,end,doc=checked_request(args[0].encode(),args[1],Path('/andarium-tools'),volume)
    # Local exclusive marker consumes this guest invocation, even on error.
    fd=os.open('/andarium-compact-executed',os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    os.close(fd)
    views=Path('/andarium-compact-views')
    scratch=Path('/andarium-compact-scratch')
    for p in (views,scratch):p.mkdir(mode=0o700,exist_ok=False)
    result=run_guest(volume=volume,views=views,writer=Path('/andarium-compact-writer'),
        scratch=scratch,generation=doc['generation'],plan=plan,evidence=doc['dashboard'],
        budget=budget,deadline=end)
    print('COMPACT_LOCAL_RESULT='+encode(result|{'request_sha256':args[1]}).decode().strip(),flush=True)

if __name__=='__main__':
    main(sys.argv[1:])
