"""Offline composition of pinned research controllers; no SDK or provider calls.
Three fixed namespace workers own work, termination and reconciliation separately.
The parent measures their loopback counters and owns the bounded local application
socket. This is a trusted fixture composition, not arbitrary SDK containment.
"""
import time
from threading import Lock
from types import MappingProxyType

from modal_application_boundary import OfflineBoundary
from modal_namespace_observer import NamespaceProbe, sample, delta
from modal_volume_inspection_contract import (
    PHASES, RECEIPT, INSPECTION, uint, lifecycle_screen, capacity_screen,
    financial_screen,
)

# Reserve at least the fixture's one readiness byte plus one command and ack
# per phase. This is deliberately conservative, not a physical network count.
CONTROL_ALLOWANCE = 4


class CombinedError(ValueError):
    pass


class OfflineCombinedController:
    def __init__(self, app_caps, management_caps, uncertainty, *, capacity,
                 financial, seconds, cleanup_seconds, reconciliation_seconds):
        for values in (app_caps, management_caps, uncertainty):
            if type(values) is not dict or set(values) != set(PHASES):
                raise CombinedError('complete phase budgets required')
            for value in values.values():
                if uint(value) == 0:
                    raise CombinedError('nonzero phase budget required')
        if any(uncertainty[p]+CONTROL_ALLOWANCE >= management_caps[p] for p in PHASES):
            raise CombinedError('management allowance insufficient')
        lifecycle_screen({p: app_caps[p]+management_caps[p] for p in PHASES},
                         receipt_bytes=RECEIPT, receipt_allowances=4, retries=0)
        self.capacity = capacity_screen(**capacity)
        self.financial = financial_screen(**financial)
        self.app = OfflineBoundary(dict(app_caps), seconds=seconds,
                                   cleanup_seconds=cleanup_seconds,
                                   reconciliation_seconds=reconciliation_seconds)
        self.management = MappingProxyType(dict(management_caps))
        self.uncertainty = MappingProxyType(dict(uncertainty))
        self.measured = dict.fromkeys(PHASES)
        self.states = dict.fromkeys(PHASES, 'NOT_ATTEMPTED')
        self.errors = []
        self.probes = {}
        self.index = 0
        self.lock = Lock()
        self.closed = False
        try:
            # Each worker is launched once, before ordinary work. Unused phase
            # entries in each probe are never invoked. No live allocation.
            for key, index in (('work', 0), ('termination', 6), ('reconciliation', 7)):
                remaining = self.app.end-time.monotonic()
                if remaining <= cleanup_seconds:
                    raise TimeoutError('startup consumed work deadline')
                probe = NamespaceProbe(
                    {p: self.management[p]-CONTROL_ALLOWANCE for p in PHASES},
                    dict(self.uncertainty), seconds=remaining,
                    cleanup_seconds=cleanup_seconds,
                    reconciliation_seconds=reconciliation_seconds)
                self.probes[key] = probe
                # Pinned NamespaceProbe has no start-index or absolute-clock API.
                # Bind its cursor once and only tighten its original deadlines.
                probe.index = index
                for attr in ('end', 'work_end', 'termination_end'):
                    setattr(probe, attr, min(getattr(probe, attr), getattr(self.app, attr)))
                if time.monotonic() >= self.app.work_end:
                    raise TimeoutError('startup exceeded shared work deadline')
            if len({p.baseline[0][0] for p in self.probes.values()}) != 3:
                raise CombinedError('worker namespaces not distinct')
        except BaseException:
            self.close()
            raise

    def exchange(self, phase, request, sock, *, command=b'N'):
        if not self.lock.acquire(blocking=False):
            raise CombinedError('concurrent exchange prohibited')
        try:
            if self.closed or self.index >= len(PHASES) or PHASES[self.index] != phase:
                raise CombinedError('closed, out of order or repeated phase')
            cleanup = phase in PHASES[6:]
            self.index += 1
            self.states[phase] = 'FAILED'
            probe = self.probes[phase if cleanup else 'work']
            before = probe.baseline
            error = None
            response = None
            try:
                probe.phase(phase, command)
            except Exception as exc:
                error = exc
                self.errors.append((phase, 'management', str(exc)))
            # Do not send ordinary application data after management failure.
            # Cleanup retains its own worker, deadline and application reserve.
            if error is None or cleanup:
                try:
                    response = self.app.exchange(phase, request, sock)
                except Exception as exc:
                    self.errors.append((phase, 'application', str(exc)))
                    if error is None:
                        error = exc
            try:
                # Include any traffic between phases and during application IO.
                # If a worker died before the last sample, the phase is unknown.
                after = sample(probe.process.pid, before[0])
                self.measured[phase] = delta(before, after)
                probe.baseline = after
                if self.measured[phase]+self.uncertainty[phase]+CONTROL_ALLOWANCE > self.management[phase]:
                    raise CombinedError('observed management threshold exceeded')
                end = self.app.work_end if not cleanup else self.app.termination_end if phase == 'termination' else self.app.end
                if time.monotonic() >= end:
                    raise TimeoutError('combined phase deadline')
            except Exception as exc:
                self.errors.append((phase, 'measurement', str(exc)))
                if error is None:
                    error = exc
            if error is not None:
                if not cleanup:
                    self.index = 6
                    self.app.abandon_work()
                    self._stop('work')
                else:
                    self._stop(phase)
                raise error
            self.states[phase] = 'LOCAL_COMPLETE'
            # The fixed worker has no autonomous traffic after its acknowledgement.
            if phase == 'receipt':
                self._stop('work')
            elif cleanup:
                self._stop(phase)
            return response
        finally:
            self.lock.release()

    def _stop(self, key):
        probe = self.probes.get(key)
        if probe is not None:
            probe.close()

    def report(self):
        with self.lock:
            app = self.app.report()
            known = sum(v for v in self.measured.values() if v is not None)
            allowances = sum(self.uncertainty[p]+CONTROL_ALLOWANCE for p in PHASES
                             if self.measured[p] is not None)
            total = app['total']+known+allowances
            complete = all(v is not None for v in self.measured.values())
            return {'application': app, 'observed_management_bytes': dict(self.measured),
                    'states': dict(self.states), 'errors': list(self.errors),
                    'measurement_complete': complete,
                    'partial_plus_allowances': total,
                    'complete_plus_allowances': total if complete else None,
                    'reservation': INSPECTION,
                    'cleanup_reserved': sum(self.app.caps[p]+self.management[p] for p in PHASES[6:]),
                    'local_workers': {k: v.process.poll() for k,v in self.probes.items()},
                    'local_policy_pass': complete and not self.errors and total <= INSPECTION
                    and all(s == 'LOCAL_COMPLETE' for s in self.states.values()),
                    'capacity_screen': dict(self.capacity), 'financial_screen': dict(self.financial),
                    'provider_transport_verified': False, 'physical_wire_verified': False,
                    'provider_retry_verified': False, 'remote_cleanup_verified': False,
                    'live_admitted': False}

    def close(self):
        with self.lock:
            self.closed = True
            first = None
            for key in self.probes:
                try:
                    self._stop(key)
                except Exception as exc:
                    if first is None:
                        first = exc
            if first is not None:
                raise first

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
