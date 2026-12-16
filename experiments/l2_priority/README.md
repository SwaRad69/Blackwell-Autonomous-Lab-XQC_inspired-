# L2 eviction priority after ordinary and asynchronous replay

This experiment tests M1. The pressure calibration reproduced an initial eviction-priority effect. The positive path interaction observed in the replay pilot failed the fresh-process replication. See the [technical results](../../reports/TECHNICAL_REPORT.md), [fixed replay design](../../research/M1_REPLAY_FREEZE.md) and [memory-system discovery review](../../research/discovery-memory.md).

## Question and controls

Does the benefit of first requesting `evict_last` on a hot region persist after rereading the same bytes through ordinary LDG and per-thread LDGSTS? Both replay variants request `.cg`, read the same 16-byte vectors, use the same grid and consume all four words in a checksum. The LDGSTS path waits for each thread's own copy and reads its own 16-byte shared slot. Replay performance is outside the primary timing window. The experiment uses PTX 7.4 on a virtual `sm_80` target and Driver API JIT on the local CC 12.0 GPU. [PTX ISA](https://docs.nvidia.com/cuda/archive/11.4.4/parallel-thread-execution/index.html)

Each trial runs in one stream. The hot region is reset with an explicit-normal sweep, after which a disjoint region washes prior state. A warm-up with the assigned priority is followed by the replay, the assigned pressure and the dependent probe. The pressure region is separate from both the hot region and the wash region. The probe visits distinct 128-byte records following a seeded permutation. Its endpoint and each warm, replay and pressure checksum are verified after timing. CPU fixtures verify the schedule, generated inputs and host-side validation logic. The [guarded smoke run](../../results/raw/m1-smoke-01.jsonl) passed compiled-path correctness for both instruction variants.

| Profile | Conditions | Bounds |
| --- | --- | --- |
| `smoke` | Six checks cover LDG and LDGSTS, three replay policies and three warm policies with zero pressure. | One block of randomized conditions, 128 KiB hot data, 128 dependent steps per probe, under 1 MiB in explicit device allocations. |
| `calibration` | Always-warm, first-tagged at twice nominal L2, and normal/last without replay at one selected pressure. | One to four blocks of four conditions, 1 or 3 MiB hot data, 1,024 steps per probe. |
| `replay` | Four calibration conditions and twelve combinations of warm priority, replay path and replay priority. | One to four blocks of 16 conditions. Starts at one block following the safety smoke test and calibration. |

For non-smoke runs, each wash and pressure allocation is at most 64 MiB, and the total explicit allocation is below 132 MiB. A sweep uses at most 256 CTAs of 128 threads, and each probe uses a single thread. No block waits on any other block. Retain the initial 30-second watchdog cap. Monitor the actual time independently of this code. A guard rejection, JIT or CUDA API failure, checksum mismatch, or unreliable control ends that run. There are no direct hardware invocations in the CPU checks.

## Reproduction

From the repository root, the following commands exercise the plan and fixtures on the CPU only.

```powershell
python -I -B -m unittest discover -s experiments/l2_priority -p test_pilot.py -v
python -I -B experiments/l2_priority/run.py --profile replay --pressure-quarters 5 --dry-run
```

For hardware execution, attach the child command to the project's validated watchdog using the reset monitor and telemetry arrangement accepted for this device. Set `--seconds 30` and the reviewed `--device-mib 512` declaration, which covers both explicit allocations and CUDA context overhead. Supply a new watchdog report and a separate new child JSONL output in `results/raw`. Check cooling and stock conditions, confirm user presence where required, and reserve the coordinator's GPU queue before activation. The child requires the watchdog marker and uses the driver with its disk cache disabled. Pass this child command after the watchdog's `--` argument separator, using the verified Python executable path.

```powershell
python -I -B experiments/l2_priority/run.py --profile smoke --out results/raw/m1-smoke.jsonl
```

After smoke success, run `--profile calibration` with `--pressure-quarters` set to 0, 3, 5 and 8 in separate bounded and cooled jobs. Start with the 1 MiB region and one block per job. L2 size comes from the active CUDA device attribute. Parameter values express quarters of nominal L2. Compare hot hint effects at each pressure and check that the reference conditions distinguish warmer from colder latency distributions. If a stable positive initial-tag effect appears, choose the lowest tested pressure with detectable separation and freeze that choice before evaluating replay. Repeat the qualifying control cells in fresh processes before trusting an equivalence result. If no pressure gives reproducible separation, report the assay sensitivity limit and stop the replay branch.

Change the child to `--profile replay` only after calibration. Start with the same hot size and frozen pressure, a new seed, and offset 0. Vary `--seed` and `--offset-kib` across independent fresh processes for held-out confirmation. Keep the 3 MiB region as a held-out check if the 1 MiB result warrants replication. Record every scheduled condition, restart, failure and exclusions. Preserve the raw files with the code revision and watchdog telemetry. The binary lowering of the two replay paths and hint descriptors is unverified if the local toolchain cannot produce disassembly.

## Interpretation

Use cycles divided by completed steps for successful probes. Report warm and high-pressure first-tagged references alongside the no-replay tag effect. Distinct hot and cold timing distributions establish dynamic range, and a positive no-replay tag effect establishes sensitivity to eviction priority. A complete randomized block is the paired analysis unit. Compare the normal-minus-last warm-priority difference between the two replay paths at the same replay hint. The primary comparison uses default replay. Explicit `evict_normal` and `evict_unchanged` are controls that help distinguish retagging from the effect of an extra read. Report both path means/medians and the paired interaction in cycles per step. Check whether probe SM, trial order, selected pressure, or telemetry account for the contrast. Preserve incomplete blocks and aborts for the audit.

For a confirmatory comparison, freeze a practically meaningful margin and interval method from the calibration controls and precision before viewing new replay data. Use independent guarded jobs as clusters for uncertainty. Unstable references, overlap with both meaningful positive and negative effects, or insufficient independent jobs leave the comparison inconclusive. The probe estimates relative latency and cannot on its own establish an exact cache hit rate or physical mechanism.
