# PDL same-shape replication freeze

Recorded 2026-12-17 at 08:25 local time after the guarded smoke and the first pilot. The smoke and all 126 pilot launches passed exact recurrence, edge readback and ordering checks. The clock markers in the pilot share a 32-tick lattice. The spare-long positive control shows early consumption on programmatic-with-trigger and both launch-order arms. The full-completion controls show none.

The primary engineering comparison remains `two-wave-short`. Pilot medians were 3,200 ticks for launch-order/no-trigger, 3,568 for programmatic/trigger and 4,352 for programmatic/no-trigger. The longer spare case had the opposite ranking against the explicit trigger. Keep those diagnostics and the two-wave-long shape as part of the full result.

Run four fresh guarded processes with the unchanged `run.py --mode pilot`, seeds 362601, 362602, 362603 and 362604. Each process collects six seed-matched randomized rounds per shape. For each round and each programmatic baseline, compute baseline minus launch-order/no-trigger in device marker ticks and divide by the baseline duration for percentage savings. A practical improvement at the short shape requires the median paired savings against each baseline in **every fresh process** to exceed 5% and 64 ticks, with early launch-order/no-trigger overlap above 64 ticks in that shape and an overlap-positive spare-long control in every process. All exact and guard checks must pass. Report all process-level results and their range, with rounds nested within their process. The test does not infer trigger overhead unless the full-edge and launch-order trigger controls independently support it. Timing hardware throttling, WDDM effects, and common operating conditions limit the scope.

- Runner `experiments/cycle2/pdl/run.py` SHA-256 `4cf92f77ee16b4d0410c9fffb2a9b2ee5899dbcb1ac83e597e9edcf761f56925`
- PTX template `experiments/cycle2/pdl/kernels.ptx` SHA-256 `a850334a72c550efe3e990c1cfb7e31e16d24ac3e6f5f550eda8cf8a57c3a9af`
- [Pilot trials](../../results/raw/cycle2/pdl-pilot.json) · [Design](../../experiments/cycle2/pdl/PROTOCOL.md)
