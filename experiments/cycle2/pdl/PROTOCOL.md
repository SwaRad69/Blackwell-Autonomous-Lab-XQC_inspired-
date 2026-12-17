# PDL graph-port experiment

This CPU-prepared experiment tests whether the documented launch-order graph edge avoids a producer-side programmatic trigger cost and retains useful overlap on the stock RTX 5060 Laptop GPU. A result would describe the device and driver configuration at the exposed graph interface. The documented rendering of PDL and the existing GB200/H100 trigger-regression results establish the baselines. [Discovery and closest evidence](../../../research/cycle2/scheduling.md)

The additional [OpenTallas RTX PRO 6000 measurements](https://git.mitgai.net/bojieli/ai-infra-book/blob/main/calculations/sources/opentallas/blackwell-sync-latency-notes.md) cover near-empty plain graph and PDL chains. This pilot puts a finite dependent workload on both sides of the documented trigger site to separate graph-edge eligibility, producer dispatch, and useful overlap.

## Interventions and measurements

Build six acyclic two-node graphs per shape. Each producer variant executes the same bounded integer recurrence; only the explicit `griddepcontrol.launch_dependents` differs in source. The downstream independent prefix uses the same code in all cells and reads the producer only after `griddepcontrol.wait`. The three edges are full completion, conventional programmatic, and launch order. Read the complete edge bytes back from the driver before graph instantiation to verify each treatment. The full-port throughput contrast separates the instruction from useful concurrency where the driver preserves the trigger. The launch-order pair checks the same comparison when launch eligibility ignores the trigger. The no-trigger conventional edge is the strongest prior-art alternative. [CUDA PDL guide](https://docs.nvidia.com/cuda/cuda-programming-guide/04-special-topics/programmatic-dependent-launch.html) · [PyTorch Inductor #203751](https://github.com/pytorch/pytorch/issues/203751)

Seeded recurrence outputs, timer ordering and one-way synchronization are checked for every CTA, including untimed warmups. One lane per CTA logs `%globaltimer` and `%smid`. All timestamp intervals in the artifact are reported as ticks. Per-graph diagnostics cover producer start spread, producer span, earliest consumer start relative to the final observed producer-tail marker, and producer-start to final consumer-done markers. Those are software marker intervals, with clock granularity and last writes outside the marker span. Host duration is secondary and excludes explicit data copies, but includes context synchronization and WDDM effects. All six arms in a round share a seed and run in randomized order.

| Mode / shape | Producer and consumer CTAs | Producer prefix / tail, consumer prefix loop trips | Work |
| --- | --- | --- | --- |
| `smoke` | 4 and 2 | 128 / 512, 192 | 12 graph launches total, one warmup and one observation per condition |
| `pilot` spare-long | Half the device SM count for both | 1536 / 4096, 2048 | 42 graph launches, one warmup and six recorded observations per condition |
| `pilot` two-wave-short | Twice queried theoretical producer residency, half the SM count for consumer | 64 / 256, 512 | At most 208 / 52 CTAs, 42 graph launches |
| `pilot` two-wave-long | Same as two-wave-short | 1536 / 4096, 2048 | At most 208 / 52 CTAs, 42 graph launches |

Each CTA has 32 threads, with one active in the recurrence. Producer dynamic shared reservation is 32 KiB. Query occupancy for both producer binaries and reject a mismatch. Two waves mean twice the standalone theoretical residency, so producer admission in overlap can differ. The program caps each loop and launch and uses at most 10,404 explicit device bytes. No memory spin or producer dependency on consumer progress exists. The driver's supported wait can finish when the preceding producer completes even when the driver serializes whole graphs. Review the hardware gate and run through the existing watchdog. The example commands keep the initial 20-second supervisory limit and a 512 MiB declaration for runtime overhead.

## Outcome rules

Smoke must pass edge, sentinel, integral oracles and serialized marker ordering, and can pass with no measurable overlap. In the pilot, require one spare-long early arm to show overlap above two observed timer quanta consistently against full completion. If no arm shows such overlap, the assay cannot identify the optimization. Treat the multi-wave-short phase as the primary dispatch stress. Compare launch-order/omitted with both conventional programmatic baselines, alongside the matched full-completion and launch-order instruction contrasts. For improvement require a consistent device marker span decrease over both conventional variants, at least 5% and two timer quanta as a candidate engineering margin. Before fresh confirmation choose the timer-granularity rule and user workload ratios from the pilot, freeze them, use a separate seed and provide paired process-level effects. Large display-scheduling intervals or a different occupancy invalidate attribution to the trigger alone. A repeated null with verified overlap is informative. An improvement without a producer-only control difference supports a graph configuration improvement, with concurrent contention or admission as alternatives for its cause.

## Commands

```powershell
python -I -B experiments/cycle2/pdl/run.py --mode cpu-check
$labPythonExe = (Get-Command python).Source
python -B -s -S experiments/watchdog/watchdog.py --supervised --seconds 20 --device-mib 512 `
    --reset-monitor d3d11 --reset-report results/raw/reset-monitor-cycle2-pdl-smoke.json `
    --report results/raw/watchdog-cycle2-pdl-smoke.json -- $labPythonExe -I -B `
    experiments/cycle2/pdl/run.py --mode smoke --out results/raw/cycle2-pdl-smoke.json
```

For the pilot use the matching new file set and `--mode pilot`. Reported case IDs, tails and trial order come from the JSON. Standalone CPU validation checks the Win64 structs, documented port bytes, fixture sentinels, recurrence oracle, generated instructions and synthetic illegal ordering. Graph creation, JIT and marker behavior require the first guarded smoke.

The installed driver DLL's export table was inspected without loading the DLL, and contains every graph and occupancy function used by this runner. For a completed artifact, `python -I -B experiments/cycle2/pdl/analyze.py results/raw/cycle2-pdl-pilot.json` reruns the raw marker and recurrence validation and reports the prespecified paired contrasts. The analyzer was tested with a synthetic complete block and a modified marker summary.

[Kernel node v1 struct](https://docs.nvidia.com/cuda/cuda-driver-api/cuda_driver_api/structCUDA__KERNEL__NODE__PARAMS__v1.html) · [Graph edge struct](https://docs.nvidia.com/cuda/cuda-driver-api/cuda_driver_api/structCUgraphEdgeData.html) · [Versioned edge API](https://docs.nvidia.com/cuda/archive/12.8.0/cuda-driver-api/group__CUDA__GRAPH.html)
