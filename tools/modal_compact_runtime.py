"""Source-only compact preparation wiring; deliberately no launch entry.

Use one already-mounted Volume root and qualified read-only donor views.
Actual Modal mount compatibility and independent post-commit durability
are separate prerequisites. No automatic preparation on import or CLI.
"""
from dataclasses import dataclass
from pathlib import Path
from time import monotonic

from modal_changed_layer import remaining, nonoverlap, real_directory, GIB
from modal_compact_topology import CompactCapacity, qualify_views
from modal_compact_layer import publish_scoped
from modal_compact_completion import admit
from modal_isolated_prepare import prepare_detached, CANDIDATE, TOOLS, PACK_INPUT
from modal_offline_repo import V5_REV, V5_PACK
from modal_companion_sources import PINS as COMPANION_PINS
from modal_clean_host_root import PREFIX as ROOT_PREFIX
from modal_retained_prepare import ROOT as DEPS_PREFIX

# Provider configuration only; no calls to Sandbox.create or Volume creation.
VOLUME_MOUNT='/andarium-volume'


def pack_view(volume):
    """Pin both the project commit and the already recovered Git pack."""
    return (volume/'andarium-offline-inputs/v5'/V5_REV/V5_PACK, PACK_INPUT)


def single_volume_mount(volume,*,expected_id):
    """Select one existing provider root; never duplicate same-Volume mounts.

    The handle must already be authenticated and hydrated by the controller.
    An SDK option signature is not evidence of actual mounted semantics.
    """
    import inspect
    if not isinstance(expected_id,str) or not expected_id.startswith('vo-') or volume.object_id!=expected_id:
        raise ValueError('exact existing Volume identity required')
    options=inspect.signature(volume.with_mount_options).parameters
    if not {'read_only','sub_path'}.issubset(options):
        raise ValueError('reviewed Volume mount option contract unavailable')
    # Explicit root resets any earlier sub_path on this handle.
    selected=volume.with_mount_options(read_only=False,sub_path='/')
    if selected.object_id!=expected_id:
        raise ValueError('Volume identity changed on configuration')
    return {VOLUME_MOUNT:selected}


@dataclass(frozen=True)
class PhaseBudget:
    publish_seconds:int
    commit_seconds:int
    independent_seconds:int

    def cutoff(self,deadline):
        if (any(type(v) is not int or v<=0 for v in vars(self).values()) or
            self.commit_seconds>=self.publish_seconds):
            raise ValueError('invalid compact phase budget')
        publish_end=deadline-self.independent_seconds
        prep_end=publish_end-self.publish_seconds
        if remaining(prep_end)<600:
            raise ValueError('inadequate original producer allowance')
        return prep_end,publish_end


def prepare_publish(*,volume,writer,generation,inputs,producer_roots,root_input,
                    hostroot,lower,image,backing,candidate,deps,donor,
                    companion_gitdirs,scratch,plan,evidence,budget,deadline,size,lfs,git):
    """Run original source producer then bounded internal publication.

    All paths and provider scope must be independently reviewed by caller.
    This function is not connected to the launch workflow. It returns
    local commit evidence only, never recovery admission or success pins.
    """
    if type(budget) is not PhaseBudget or candidate!=CANDIDATE or size!=8*GIB:
        raise ValueError('invalid compact original preparation path')
    admit(plan,evidence,deadline)
    prep_end,publish_end=budget.cutoff(deadline)
    # The producer sees only reviewed RO donors and isolated local paths.
    # A parent donor view that overlaps the writer cannot be admitted.
    view=qualify_views(volume,writer,generation,inputs,producer_roots)
    if type(companion_gitdirs) is not dict or set(companion_gitdirs)!=set(COMPANION_PINS):
        raise ValueError('exact companion donor views required')
    required={volume/ROOT_PREFIX.rstrip('/'):root_input,
              volume/DEPS_PREFIX.rstrip('/'):deps,volume/'aosp17':donor}
    required.update({volume/pin[0]:companion_gitdirs[name]
                     for name,pin in COMPANION_PINS.items()})
    source,alias=pack_view(volume)
    required[source]=alias
    if len(inputs)!=len(required) or dict(inputs)!=required:
        raise ValueError('original donor scope differs from exact retained paths')
    aliases=set(required.values())
    if set(producer_roots)!=aliases|{lower,backing,candidate,TOOLS}:
        raise ValueError('exact original producer root inventory required')
    # All original local mutable paths must be outside the provider root.
    for path in (hostroot,lower,image,backing,candidate,scratch):
        nonoverlap(volume,writer,path)
        if any(path==alias or path.is_relative_to(alias) for alias in aliases):
            raise ValueError('local path overlaps immutable donor')
    # Only the original producer owns source preparation. No fallback.
    ident=prepare_detached(root_input,hostroot,lower,image,backing,candidate,deps,donor,
                          size,prep_end,lfs,git,companion_gitdirs=companion_gitdirs)
    remaining(prep_end)
    if qualify_views(volume,writer,generation,inputs,producer_roots)!=view:
        raise ValueError('mount topology changed during original preparation')
    seal,count=publish_scoped(writer,generation,ident,image,size,plan.encoded_cap,
                              plan.remote_bytes,publish_end,budget.commit_seconds,
                              scratch=scratch,capacity=plan,volume=volume,
                              inputs=inputs,producer_roots=producer_roots)
    remaining(publish_end)
    return {'identity':ident,'manifest_sha256':seal,'encoded_bytes':count}
