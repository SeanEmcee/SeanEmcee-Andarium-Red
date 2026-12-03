"""Read-only Stage 2 evidence; never admit or allocate a build."""
from decimal import Decimal


def inspect(modal, emit=print):
    workspace = modal.Workspace.from_context()
    summary = workspace.billing.summary()
    metered = summary.metered_cost
    billed = summary.billed_cost
    if not all(isinstance(x, Decimal) and x.is_finite() for x in (metered, billed)) or metered < 0:
        raise ValueError("invalid billing summary")
    emit("GROSS_METERED_BELOW_30=" + str(metered < Decimal("30")).upper())
    emit("BILLED_COST_NONPOSITIVE=" + str(billed <= 0).upper())
    environments = list(modal.Environment.objects.list())
    names = [e.name for e in environments]
    if not names or any(not isinstance(n, str) or not n for n in names) or len(set(names)) != len(names):
        raise ValueError("invalid environment inventory")
    inventory = [(n, v.name) for n in names for v in modal.Volume.objects.list(environment_name=n)]
    if inventory.count(("main", "andarium-red-cache")) != 1:
        raise ValueError("expected cache volume not uniquely visible")
    emit("EXPECTED_CACHE_VISIBLE=TRUE")
    emit("ONLY_EXPECTED_NAMED_VOLUME_VISIBLE=" + str(len(inventory) == 1).upper())
    emit("INVENTORY_SCOPE=TOKEN_VISIBLE_ENVIRONMENTS_ONLY")
    emit("CREDIT_BALANCE_STORAGE_EGRESS_AND_HARD_LIMITS=UNVERIFIED")
    emit("BUILDER_WRITABILITY_AND_PERSISTENCE=UNVERIFIED")
    emit("STAGE2_ADMISSION=BLOCKED; NO_COMPUTE_ALLOCATED")


def selftest():
    from types import SimpleNamespace as N
    def fixture(metered=Decimal("0"), billed=Decimal("0"), names=("main",), volumes=None):
        if volumes is None:
            volumes = {"main": [N(name="andarium-red-cache")]}
        return N(Workspace=N(from_context=lambda: N(billing=N(summary=lambda: N(metered_cost=metered, billed_cost=billed)))),
                 Environment=N(objects=N(list=lambda: [N(name=n) for n in names])),
                 Volume=N(objects=N(list=lambda *, environment_name: volumes[environment_name])))
    out = []
    inspect(fixture(), out.append)
    assert "GROSS_METERED_BELOW_30=TRUE" in out and "ONLY_EXPECTED_NAMED_VOLUME_VISIBLE=TRUE" in out
    assert out[-1] == "STAGE2_ADMISSION=BLOCKED; NO_COMPUTE_ALLOCATED"
    out = []
    inspect(fixture(Decimal("30"), Decimal("1"), volumes={"main": [N(name="andarium-red-cache"), N(name="other")]}), out.append)
    assert "GROSS_METERED_BELOW_30=FALSE" in out and "BILLED_COST_NONPOSITIVE=FALSE" in out and "ONLY_EXPECTED_NAMED_VOLUME_VISIBLE=FALSE" in out
    for bad in (fixture(Decimal("NaN")), fixture(Decimal("-1")), fixture(names=()), fixture(names=("main", "main")), fixture(volumes={"main": []}), fixture(volumes={})):
        out = []
        try:
            inspect(bad, out.append)
        except (ValueError, KeyError):
            assert "EXPECTED_CACHE_VISIBLE=TRUE" not in out
        else:
            raise AssertionError("invalid evidence accepted")
    print("PASS: 8 synthetic Stage 2 evidence cases; no Modal calls")


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["--selftest"]:
        selftest()
    elif not sys.argv[1:]:
        try:
            import modal
            inspect(modal)
        except Exception:
            raise SystemExit("STAGE2_READ_ONLY_EVIDENCE_UNAVAILABLE; NO_COMPUTE_ALLOCATED") from None
    else:
        raise SystemExit("unsupported argument")
