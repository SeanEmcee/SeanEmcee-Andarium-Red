"""Local qualification contracts for one Volume with confined read/write views.

No provider import, mount creation, launch, or quota claim. A provider
controller must separately prove the actual Volume identity, exclusive
writer, durable commit, independent later reader, and account-wide usage.
"""
from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat

from modal_changed_layer import (GIB, MIB, real_directory, nonoverlap,
    mount_rows, descriptor_mount_id, readonly_mount, select_mount)
from modal_checkpoint_transport import CHUNK, MANIFEST_CAP, prefix

STORAGE_CEILING=150*GIB
EGRESS_CEILING=GIB
STORAGE_MARGIN=2*GIB
CONTROL_RESERVE=32*MIB

@dataclass(frozen=True)
class CompactCapacity:
    encoded_cap: int
    storage_used: int
    outstanding_storage: int
    egress_used: int
    outstanding_egress: int

    @property
    def remote_bytes(self):
        return self.encoded_cap+MANIFEST_CAP+4096*((self.encoded_cap+CHUNK-1)//CHUNK+2)

    @property
    def storage_reserve(self):
        return self.remote_bytes+STORAGE_MARGIN

    @property
    def transfer_reserve(self):
        # Until authenticated accounting establishes exemptions, count all
        # four full encoded transfers, metadata, and bounded control traffic.
        return 4*self.remote_bytes+CONTROL_RESERVE

    def validate(self):
        if any(type(v) is not int or v<0 for v in vars(self).values()) or not 0<self.encoded_cap<8*GIB:
            raise ValueError('invalid compact capacity evidence')
        if self.storage_used+self.outstanding_storage+self.storage_reserve>=STORAGE_CEILING:
            raise ValueError('absolute compact storage ceiling exceeded')
        if self.egress_used+self.outstanding_egress+self.transfer_reserve>=EGRESS_CEILING:
            raise ValueError('absolute compact egress ceiling exceeded')
        return self


def mount_identity(path,*,readonly,provider_root=False):
    """Resolve the visible mount by kernel descriptor, never row ordering.

    Only the externally admitted provider root may have hidden stacked
    mounts. All locally created writable aliases remain strictly unstacked.
    This does not authenticate a provider Volume or confer writer authority.
    """
    if type(readonly) is not bool or type(provider_root) is not bool or (readonly and provider_root):
        raise ValueError('invalid mount identity mode')
    real_directory(path)
    if readonly:
        return readonly_mount(path)[0]
    flags=os.O_PATH|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC
    fd=os.open(path,flags)
    try:
        rows=mount_rows(path)
        mid=descriptor_mount_id(fd)
        if not provider_root and len(rows)!=1:
            raise ValueError('local writable alias must be unstacked')
        row=select_mount(rows,mid,path)
        options=row[1].split(b',')
        super_options=row[4].split(b',')
        if (options.count(b'rw')!=1 or b'ro' in options or
            super_options.count(b'rw')!=1 or b'ro' in super_options):
            raise ValueError('effective mount or superblock is not writable')
        if os.fstatvfs(fd).f_flag & os.ST_RDONLY:
            raise ValueError('effective writable descriptor is read-only')
        first=os.fstat(fd)
        again=os.open(path,flags)
        try:
            second=os.fstat(again)
            if (descriptor_mount_id(again)!=mid or
                (first.st_dev,first.st_ino)!=(second.st_dev,second.st_ino) or
                os.fstatvfs(again).f_flag & os.ST_RDONLY or
                os.statvfs(path).f_flag & os.ST_RDONLY or
                mount_rows(path)!=rows or descriptor_mount_id(fd)!=mid):
                raise ValueError('effective writable mount changed')
            real_directory(path)
            return mid
        finally:
            os.close(again)
    finally:
        os.close(fd)


def reject_nested(path):
    with open('/proc/self/mountinfo','rb') as f:
        for row in f:
            raw=row.split(b' - ',1)[0].split(b' ')[4]
            decoded=re.sub(rb'\\([0-7]{3})',lambda m:bytes([int(m[1],8)]),raw)
            other=Path(os.fsdecode(decoded))
            if other!=path and other.is_relative_to(path):
                raise ValueError('nested mount in confined view')


def qualify_views(volume,writer,generation,inputs,producer_roots):
    """Verify actual bind identities, not provider mount configuration.

    Only the outer controller may see the writable root and checkpoint.
    Input aliases are exact read-only binds of separate donor subtrees.
    Producer root arguments enumerate every tree the isolated child binds.
    This cannot prove the provider's same-Volume support or exclusivity.
    """
    real_directory(volume)
    real_directory(writer)
    origin=volume/prefix(generation).rstrip('/')
    real_directory(origin)
    if not generation.startswith('layer-compact-') or not os.path.samefile(origin,writer):
        raise ValueError('writer is not the exact compact generation')
    if any(writer.iterdir()):
        raise ValueError('checkpoint writer must be empty')
    if not inputs or not producer_roots:
        raise ValueError('explicit donor and producer roots required')
    aliases=[alias for _,alias in inputs]
    nonoverlap(volume,writer,*aliases)
    origins=[origin]
    mids=[mount_identity(volume,readonly=False,provider_root=True),mount_identity(writer,readonly=False)]
    reject_nested(volume)
    reject_nested(writer)
    for donor,alias in inputs:
        real_directory(donor)
        real_directory(alias)
        if donor==volume or not donor.is_relative_to(volume) or not os.path.samefile(donor,alias):
            raise ValueError('donor view identity differs')
        origins.append(donor)
        mids.append(mount_identity(alias,readonly=True))
        reject_nested(alias)
    nonoverlap(*origins)
    if len(set(mids))!=len(mids):
        raise ValueError('mount views are not distinct')
    volume_device=volume.stat().st_dev
    for root in producer_roots:
        real_directory(root)
        nonoverlap(volume,writer,root)
        # A lexical sibling can still be a bind alias of the writable
        # Volume. Admit only exact reviewed RO aliases on that device.
        if root.stat().st_dev==volume_device and root not in aliases:
            raise ValueError('unreviewed producer path on Volume device')
        if root in aliases:
            mount_identity(root,readonly=True)
        reject_nested(root)
    if not set(aliases).issubset(producer_roots):
        raise ValueError('producer donor scope incomplete')
    # Verify each alias remains the same after checking every producer path.
    if [mount_identity(volume,readonly=False,provider_root=True),mount_identity(writer,readonly=False),
        *(mount_identity(a,readonly=True) for a in aliases)]!=mids:
        raise ValueError('confined mount identities changed')
    return tuple(mids)


class ScopedReadStore:
    """Read only exact checkpoint files through a fresh read-only mount.

    The caller establishes independence from the previous writer and the
    authenticated provider generation. A local bind fixture proves neither.
    """
    def __init__(self,mount,generation):
        self.mount=Path(mount)
        self.root=prefix(generation)
        if not generation.startswith('layer-compact-'):
            raise ValueError('compact reader requires compact generation')
        self.mount_id=mount_identity(self.mount,readonly=True)
        reject_nested(self.mount)

    def read(self,path):
        if not path.startswith(self.root):
            raise ValueError('outside compact read scope')
        name=path[len(self.root):]
        if name not in ('attempt.json','manifest.json') and not re.fullmatch(r'[0-9]{8}\.bin',name):
            raise ValueError('invalid compact checkpoint object')
        if mount_identity(self.mount,readonly=True)!=self.mount_id:
            raise ValueError('compact read mount changed')
        root=os.open(self.mount,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
        try:
            if descriptor_mount_id(root)!=self.mount_id:
                raise ValueError('compact reader mount changed')
            fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=root)
            with os.fdopen(fd,'rb') as f:
                before=os.fstat(f.fileno())
                if (not stat.S_ISREG(before.st_mode) or before.st_nlink!=1 or
                    descriptor_mount_id(f.fileno())!=self.mount_id):
                    raise ValueError('invalid scoped checkpoint object')
                while block:=f.read(MIB):
                    yield block
                after=os.fstat(f.fileno())
                if (before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(after.st_size,after.st_mtime_ns,after.st_ctime_ns):
                    raise ValueError('checkpoint object changed during read')
            if mount_identity(self.mount,readonly=True)!=self.mount_id:
                raise ValueError('compact read mount changed')
        finally:
            os.close(root)
