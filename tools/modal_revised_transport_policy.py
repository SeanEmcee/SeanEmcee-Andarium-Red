"""Offline revised-policy experiment. No provider calls or live authority.
Observe Linux loopback counters independently of AF_UNIX application exchanges.
RX+TX deliberately double-counts loopback packets; it is neither physical wire
traffic nor Modal billing. Only traffic in the observed namespace is measured.
"""
from pathlib import Path
import os
import time
from threading import Lock
from types import MappingProxyType

from modal_application_boundary import OfflineBoundary
from modal_volume_inspection_contract import (
    PHASES, RECEIPT, INSPECTION, uint, lifecycle_screen, capacity_screen,
    financial_screen,
)


class PolicyError(ValueError):
    pass


def loopback_sample():
    """Kernel counters, not bytes claimed by a request or peer."""
    root = Path('/sys/class/net/lo')
    def identity():
        return (os.stat('/proc/self/ns/net').st_ino,
                int((root / 'ifindex').read_text()))
    ident = identity()
    rx = uint(int((root / 'statistics/rx_bytes').read_text()))
    tx = uint(int((root / 'statistics/tx_bytes').read_text()))
    if identity() != ident:
        raise PolicyError('observer identity drift')
    return ident, rx, tx


def observed_delta(before, after):
    if before[0] != after[0] or any(a < b for a, b in zip(after[1:], before[1:])):
        raise PolicyError('observer identity changed or counter reset')
    return sum(a-b for a, b in zip(after[1:], before[1:]))


class OfflineRevisedPolicy:
    """Trusted local test controller; not an adapter for arbitrary SDK code.
    Application and observed management budgets are disjoint within each phase.
    The management budget is a measured stop threshold, NOT a preventive cap.
    """
    def __init__(self, app_caps, management_caps, uncertainty, *, capacity, financial,
                 seconds, cleanup_seconds, reconciliation_seconds):
        for values in (app_caps, management_caps, uncertainty):
            if type(values) is not dict or set(values) != set(PHASES):
                raise PolicyError('complete phase partition required')
            if any(uint(v) == 0 for v in values.values()):
                raise PolicyError('positive reservation required')
        if any(uncertainty[p] >= management_caps[p] for p in PHASES):
            raise PolicyError('management budget must include uncertainty and measurement')
        combined = {p: app_caps[p] + management_caps[p] for p in PHASES}
        lifecycle_screen(combined, receipt_bytes=RECEIPT, receipt_allowances=4, retries=0)
        self.capacity = capacity_screen(**capacity)
        self.financial = financial_screen(**financial)
        self.app = OfflineBoundary(dict(app_caps), seconds=seconds,
                                   cleanup_seconds=cleanup_seconds,
                                   reconciliation_seconds=reconciliation_seconds)
        self.management = MappingProxyType(dict(management_caps))
        self.uncertainty = MappingProxyType(dict(uncertainty))
        self.baseline = loopback_sample()
        self.measurements = dict.fromkeys(PHASES)
        self.states = dict.fromkeys(PHASES, 'NOT_ATTEMPTED')
        self.errors = []
        self.index = 0
        self.lock = Lock()

    def _measure(self, phase):
        current = loopback_sample()
        value = observed_delta(self.baseline, current)
        self.measurements[phase] = value
        if value + self.uncertainty[phase] > self.management[phase]:
            raise PolicyError('observed management threshold exceeded')
        return current

    def _record(self, phase, error):
        self.errors.append((phase, type(error).__name__, str(error)))

    def exchange(self, phase, request, sock):
        if not self.lock.acquire(blocking=False):
            raise PolicyError('concurrent exchange prohibited')
        try:
            if self.index >= len(PHASES) or PHASES[self.index] != phase:
                raise PolicyError('phase order or repeated attempt')
            self.index += 1
            self.states[phase] = 'FAILED'
            cleanup = phase in PHASES[6:]
            error = None
            response = None
            try:
                self._measure(phase)  # includes traffic since previous sample
            except Exception as exc:
                self._record(phase, exc)
                error = exc
            # Cleanup is attempted even after an observer failure or an overrun.
            if error is None or cleanup:
                try:
                    response = self.app.exchange(phase, request, sock)
                except Exception as exc:
                    self._record(phase, exc)
                    if error is None:
                        error = exc
            self.measurements[phase] = None
            try:
                current = loopback_sample()
                self.measurements[phase] = observed_delta(self.baseline, current)
                self.baseline = current
                if self.measurements[phase] + self.uncertainty[phase] > self.management[phase]:
                    raise PolicyError('observed management threshold exceeded')
                end = self.app.work_end if not cleanup else self.app.termination_end if phase == 'termination' else self.app.end
                if time.monotonic() >= end:
                    raise TimeoutError('measurement exceeded phase deadline')
            except Exception as exc:
                self._record(phase, exc)
                if error is None:
                    error = exc
            if error is not None:
                if not cleanup:
                    self.index = 6
                    self.app.abandon_work()
                raise error
            self.states[phase] = 'LOCAL_COMPLETE'
            return response
        finally:
            self.lock.release()

    def report(self):
        with self.lock:
            app = self.app.report()
            measured = sum(v for v in self.measurements.values() if v is not None)
            uncertainty = sum(self.uncertainty[p] for p in PHASES if self.measurements[p] is not None)
            complete = all(s == 'LOCAL_COMPLETE' for s in self.states.values())
            combined = app['total'] + measured + uncertainty
            measurement_complete = all(v is not None for v in self.measurements.values())
            return {'application': app, 'observed_management_bytes': dict(self.measurements),
                    'management_uncertainty': dict(self.uncertainty), 'states': dict(self.states),
                    'errors': list(self.errors),
                    'measurement_complete': measurement_complete,
                    'observed_partial_plus_uncertainty': combined,
                    'measured_plus_uncertainty': combined if measurement_complete else None,
                    'reservation': INSPECTION,
                    'cleanup_reserved': sum(self.management[p] + self.app.caps[p] for p in PHASES[6:]),
                    'local_policy_pass': complete and measurement_complete and not self.errors and combined <= INSPECTION,
                    'capacity_screen': dict(self.capacity), 'financial_screen': dict(self.financial),
                    'management_hard_cap_verified': False, 'provider_retry_verified': False,
                    'physical_wire_verified': False, 'provider_transport_verified': False,
                    'remote_cleanup_verified': False, 'live_admitted': False}
