# Modal Android 17 readiness handoff

- Baseline: feature/andd-memory-tuning `9c8ef6179fc2eac39b206f6afdd2beff350aa999`; recovery main `6be688b9a3c837915f36edb00f3a42c65b5995de`; readiness parent `d955a1b9771565156008cbd74ff79f79c2e952fa`.
- Run 46082770567: producer contract passed, persisted marker identities/pin count/sample matched; Modal 1.6.4 Image.hydrate() raised unsupported on-demand hydration before billing.
- Fix: use documented Image.from_id() lookup and check object_id; retain marker verification, explicitly separate historical pin count/sample from fresh full restore; fail closed if billing API inaccessible. No Modal compute allocation, image build, source transfer, or compiler invocation.
- Local SDK-shaped fixture: original failure reproduced; corrected positive and six negative cases passed (marker, pin count, sample, returned ID, lookup failure, billing failure). Not a live SDK or restore test. Existing producer contract will rerun in CI.
- Persistent cache: andarium-red-cache/andarium-snapshot/{snapshot_created.json,snapshot_verified.json}; image im-01M83T5HTZS15J4ARK4DE1JYMA; Kernarium pin fbe12ee72d195f0241c4fc24090a98b259026604 unchanged. Existing producer owns output paths; no changes to producer or output.
- Next: inspect the single push-triggered readiness run; billing API reachability does not prove a hard zero-out-of-pocket guard. No compile until adequate writable x86_64 builder and spending guard are verified. Full pin validation, Android proof, IPA and physical device acceptance remain pending.
