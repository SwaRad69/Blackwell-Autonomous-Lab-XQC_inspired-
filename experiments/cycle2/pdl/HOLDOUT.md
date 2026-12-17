# Held-out PDL graph shape

Prespecification after opening the original pilot and before the held-out launch, local date 2026-12-17. Run this shape only after the same-shape confirmation and hardware gate. Its purpose is to test whether the *graph-edge admission* result transfers to an unseen geometry in the same environment. A trigger-dispatch improvement is a separate hypothesis. The pilot's complete-edge producer metrics did not show a reproducible trigger penalty.

The held-out shape has `ceil(1.5 × standalone producer wave)` producer CTAs and half the runtime SM count of consumer CTAs. For the observed 26 SMs and three producer CTAs/SM, that is 117 and 13 CTAs. These use the pilot's block size, 32 KiB producer shared-memory reservation, PTX, graph API, oracle, and exact read-back graph checks. The producer executes 96 prefix and 320 tail recurrence steps, and the consumer executes 768 independent prefix steps. Both launch occupancy and critical-path ratio differ from the pilot's short two-wave workload. All loops remain finite and no code depends on concurrent execution to finish. Observed geometry allocates 5,204 explicit bytes. The hardware guard limits and maximum allowed occupancy and CTA dimensions are unchanged.

Use seed 2300101, with one validated warmup and six measured block-randomized executions per graph cell. All six arms share a seed within each block. Exclude only the predeclared warmup from contrasts. Check both early and full-completion edges as in the pilot. The smoke and pilot marker differences are multiples of 32 ticks, so use 64 ticks as the two-quantum floor. For each standard programmatic baseline separately, report the paired percentage speedup relative to its graph span and the raw tick difference. Transfer is supported if the launch-order/plain graph is faster in at least five of six measured blocks versus each conventional baseline, the median reduction exceeds 5% and 64 ticks versus each, and the raw CTA traces show consistently earlier admission than conventional explicit-trigger. The six blocks within this process are not independent hardware instances.

Also report launch-order with trigger and both complete-edge controls. Compare producer span and start spread to check whether they plausibly explain the timing change. An earlier consumer start with similar producer spans or with an advantage shared by both launch-order variants supports eligibility/overlap over a removed per-CTA instruction cost. A failed holdout is evidence for shape dependence. Do not retune this shape based on its result.

```powershell
python -I -B experiments/cycle2/pdl/confirm.py --cpu-check
$labPythonExe = (Get-Command python).Source
python -B -s -S experiments/watchdog/watchdog.py --supervised --seconds 20 --device-mib 512 `
    --reset-monitor d3d11 --reset-report results/raw/cycle2/reset-monitor-pdl-holdout-01.json `
    --report results/raw/cycle2/watchdog-pdl-holdout-01.json -- $labPythonExe -I -B `
    experiments/cycle2/pdl/confirm.py --seed 2300101 --out results/raw/cycle2/pdl-holdout-01.json
python -I -B experiments/cycle2/pdl/analyze.py results/raw/cycle2/pdl-holdout-01.json
```

[Original protocol](PROTOCOL.md) · [Pilot raw traces](../../../results/raw/cycle2/pdl-pilot.json)
