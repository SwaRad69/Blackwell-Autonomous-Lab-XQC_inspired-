# Cycle 2 assignments

| Thread | Question | Owned record |
| --- | --- | --- |
| Scheduling | Dependency release, persistent execution or scheduling benefits on mobile SM120 | [Scheduling](../../research/cycle2/scheduling.md) |
| Data movement | Tensor-map reuse, tensor movements and alternative load paths | [Data movement](../../research/cycle2/data_movement.md) |
| Graphics and media | Texture, surfaces and accessible non-compute engines | [Graphics and media](../../research/cycle2/graphics_media.md) |
| Compute and collectives | Atomic, reduction, conversion and scheduling mechanisms | [Compute and collectives](../../research/cycle2/compute_collectives.md) |
| Novelty review | Existing studies against candidate claims, focusing on GB206 and SM120 | [Novelty](../../research/cycle2/novelty.md) |
| Coordinator | Additional leads, independent synthesis, selection, safety gate and integration | [Current state](STATUS.md) |

The first session ended during CPU preparation. Scheduling, graphics and compute notes survived. The other findings were recovered from the agent messages. The four original requested specialists were reactivated after the resume.

| Resumed thread | Work in progress and explicit handoff |
| --- | --- |
| `cycle2_data` | Primary D2 PTX, exact probes and frozen smoke, pilot and confirmation plans under `experiments/cycle2/reduction_semantics/`. |
| `cycle2_novelty` | Exact official PTX revision change, nearest counterexamples and critical interpretation limits for D2. |
| `cycle2_pipeline` | Independent precision oracle and corroboration of reduction scope, with a conditional atomic timing recommendation. |
| `cycle2_scheduling` | Secondary PDL host and bounded experiment under `experiments/cycle2/pdl/`. |

The coordinator owns hardware launches. Each thread leaves the first-cycle records intact.

## Completed evidence

- `cycle2_data` delivered and CPU-tested the frozen D2 probe and data-movement literature record.
- `cycle2_pipeline` implemented an independent FP32 oracle and verified both cohorts and their guard artifacts.
- `cycle2_scheduling` delivered the timing harness, analyzer and prespecified holdout. Its pilot analysis distinguished earlier consumer timing from removal of producer trigger overhead.
- `cycle2_novelty` independently audited D2 and PDL prior art, then recomputed all PDL outputs, ordered blocks, contrasts and guard provenance after the last resume.
- The coordinator executed all ten guarded jobs, applied the unchanged confirmation criteria, closed hardware testing and assembled the reports. Texture, descriptor and atomic timing leads remain in the discovery notes.
