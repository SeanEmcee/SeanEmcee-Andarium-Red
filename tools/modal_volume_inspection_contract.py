"""Offline planning screen, never a provider controller or admission authority.

The existing live_transport_gate remains unconditional. These computations
separate the two transport boundaries without releasing any reservation.
"""
from decimal import Decimal as D

GIB = 1024**3
MIB = 1024**2
INSPECTION = 32*MIB
RECEIPT = 256*1024
ARCHIVES = 578169163
CHECKPOINT_STORAGE = 2390818816
CHECKPOINT_EGRESS = 1006895104
PHASES = ('authentication', 'inventory_billing', 'create_readiness', 'staging',
          'execution', 'receipt', 'termination', 'reconciliation')
KNOWN_BLOCKED_JS = 'e2b9471f55b160328439a347c117f87a21ac7b69'


def uint(value):
    if type(value) is not int or value < 0:
        raise ValueError('nonnegative exact integer required')
    return value


def money(value):
    if type(value) is not D or not value.is_finite() or value < 0:
        raise ValueError('nonnegative finite Decimal required')
    return value


def capacity_screen(*, storage_used, egress_used, outstanding_storage,
                    outstanding_egress, checkpoint_storage, checkpoint_egress):
    """Retain the old reservation, even with documented mounted read exemption."""
    for v in (storage_used, egress_used, outstanding_storage, outstanding_egress,
              checkpoint_storage, checkpoint_egress):
        uint(v)
    if checkpoint_storage < CHECKPOINT_STORAGE or checkpoint_egress < CHECKPOINT_EGRESS:
        raise ValueError('checkpoint reservation weakened')
    storage = storage_used + outstanding_storage + checkpoint_storage
    egress = egress_used + outstanding_egress + checkpoint_egress + INSPECTION
    if storage >= 150*GIB or egress >= GIB:
        raise ValueError('strict workspace ceiling exceeded')
    return {'storage_unreserved_bytes':150*GIB-storage-1,
            'egress_unreserved_bytes':GIB-egress-1,
            'mounted_archive_read_cap':ARCHIVES,
            'workspace_inspection_reserve':INSPECTION,
            'external_lifecycle_cap':INSPECTION,
            'live_admitted':False}


def lifecycle_screen(phase_caps, *, receipt_bytes, receipt_allowances, retries):
    """Budget proposals only: no caller-supplied cap proves enforcement."""
    if type(phase_caps) is not dict or set(phase_caps) != set(PHASES):
        raise ValueError('complete lifecycle budgets required')
    if any(uint(v)==0 for v in phase_caps.values()):
        raise ValueError('nonzero phase reserves required')
    if uint(retries)!=0 or not 0<uint(receipt_bytes)<=RECEIPT or uint(receipt_allowances)!=4:
        raise ValueError('retry or receipt contract differs')
    if phase_caps['receipt'] < receipt_bytes*receipt_allowances:
        raise ValueError('receipt reserve insufficient')
    total=sum(phase_caps.values())
    if total>INSPECTION:
        raise ValueError('external lifecycle reservation exceeded')
    return {'proposed_lifecycle_bytes':total,'unassigned_bytes':INSPECTION-total,
            'receipt_payload_reserved':receipt_bytes*receipt_allowances,
            'cleanup_reserved_bytes':phase_caps['termination']+phase_caps['reconciliation'],
            'transport_enforced':False,'live_admitted':False}


def financial_screen(*, gross, compute_upper, uncertainty, billed,
                     cpu_hour, memory_gib_hour, egress_gib, other_upper):
    """Add an inspection to existing reserves, never infer authenticated rates."""
    for v in (gross, compute_upper, uncertainty, billed, cpu_hour, memory_gib_hour,
              egress_gib, other_upper):
        money(v)
    if (gross<D('3.01932453') or compute_upper<D('1.17') or uncertainty<D('0.02')
        or billed!=0 or not all(v>0 for v in (cpu_hour,memory_gib_hour,egress_gib))):
        raise ValueError('historical billing floors or zero-spend contract differ')
    cpu=max(cpu_hour/D(3600),D('0.00003942'))
    ram=max(memory_gib_hour/D(3600),D('0.00000667'))
    compute=D(300)*(cpu+2*ram)
    transfer=D(INSPECTION)/D(GIB)*egress_gib
    # Preserve original pending reserve and reserve the prospective meter delta.
    additional=2*compute+transfer+other_upper
    exposure=compute_upper+uncertainty+D(25)+D(2)+additional
    gross_exposure=gross+D(2)+additional
    if exposure>D(30) or gross_exposure>D(30):
        raise ValueError('additive inspection financial exposure exceeded')
    return {'compute_upper_usd':str(compute),'transfer_upper_usd':str(transfer),
            'additional_prospective_usd':str(additional),
            'compute_exposure_usd':str(exposure),'gross_exposure_usd':str(gross_exposure),
            'authenticated':False,'live_admitted':False}


def sdk_disposition(family, version, revision):
    """Negative qualification, not an allowlist or a private SDK workaround."""
    if family=='javascript' and (version=='0.12.0' or revision==KNOWN_BLOCKED_JS):
        return 'blocked: unused constructor retry setting and independent command-router retries'
    return 'blocked: no independently qualified complete lifecycle transport'


def live_admission(*args, **kwargs):
    # The planning contract cannot bypass the existing owner and transport gate.
    raise ValueError('live SDK hard transfer and deadline admission unverified')
