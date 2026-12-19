"""Exercise only the recovered input and writer mounts on disposable Linux tmpfs."""
import errno
import os
from pathlib import Path
import socket
import subprocess
import sys
from time import monotonic

sys.path.insert(0, str(Path(__file__).resolve().parent))
import andarium_v5_candidate as candidate
import modal_compact_guest as guest
from modal_changed_layer import mounted, remaining
from modal_compact_topology import qualify_views
from modal_isolated_prepare import exact_mount, verify_immutable_inputs
from modal_offline_repo import Guard, V5_PACK, verify_pack_input

def require(ok):
    if not ok:
        raise AssertionError('protected pack delivery check failed')


def main(work, archive):
    require(os.geteuid()==0 and {name for _,name in socket.if_nameindex()}=={'lo'})
    require(os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('RUNNER_ENVIRONMENT')=='github-hosted')
    end=monotonic()+170
    volume=Path(guest.VOLUME_MOUNT)
    writer=work/'writer'
    generation='layer-compact-v5-disposable-mount-check'
    inputs=guest.protected_layout(volume, work/'views')[-1]
    require(len(inputs)==6 and inputs[-1]==guest.pack_view(volume))
    source,view=inputs[-1]
    # Only the real pack is here. Do not create substitute copies of any other donor.
    selected=[inputs[-1]]
    inside=work/'chroot'/view.relative_to('/')
    volume.mkdir(mode=0o700)
    guest.command(end,'mount','-t','tmpfs','-o','size=448M,mode=0700,nodev,nosuid,noexec','tmpfs',str(volume))
    try:
        candidate.unpack(archive,source)
        idx=source/'objects/pack'/(V5_PACK+'.idx')
        original=idx.read_bytes()
        idx.unlink()
        try:
            guest.setup_views(volume,writer,generation,selected,end)
        except ValueError as exc:
            require('unexpected additional objects' in str(exc))
        else:
            raise AssertionError('incomplete pack accepted')
        require(not (volume/'andarium-build-checkpoints').exists() and not view.exists())
        with idx.open('xb') as f:
            f.write(original)
        live=guest.setup_views(volume,writer,generation,selected,end)
        try:
            topology=qualify_views(volume,writer,generation,selected,[view])
            verify_immutable_inputs(view)
            exact_mount(view,inside,end,readonly=True)
            try:
                verify_immutable_inputs(inside)
                require(os.path.samefile(source,inside))
                verify_pack_input(Guard(min(60,int(remaining(end))),1),inside/'objects')
                for path in (view,inside):
                    try:
                        (path/'forbidden').touch(exist_ok=False)
                    except OSError as exc:
                        require(exc.errno==errno.EROFS)
                    else:
                        raise AssertionError('writable alias')
                check=inside/'objects/pack'/idx.name
                subprocess.run(['git','verify-pack',str(check)],cwd=work,check=True,
                               timeout=remaining(end),env={'PATH':'/usr/bin:/bin','GIT_CONFIG_NOSYSTEM':'1',
                               'GIT_CONFIG_GLOBAL':'/dev/null','GIT_ALLOW_PROTOCOL':''})
            finally:
                guest.command(end,'umount',str(inside))
            require(topology==qualify_views(volume,writer,generation,selected,[view]))
            require(not any(writer.iterdir()))
        finally:
            for dst in reversed(live):
                guest.command(end,'umount',str(dst))
        require(not any(mounted(p) for p in (writer,inside,view)))
    finally:
        guest.command(end,'umount',str(volume))
    volume.rmdir()
    view.rmdir()
    print('V5_PACK_MOUNT_PASS prewrite_rejection=1 readonly_layers=2 git_verify_pack=1 writer_bytes=0 cleanup=1 provider_access=0')


if __name__=='__main__':
    main(Path(sys.argv[1]).resolve(strict=True),Path(sys.argv[2]).resolve(strict=True))
