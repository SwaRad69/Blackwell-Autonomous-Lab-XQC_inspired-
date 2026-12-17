# Independent verification

## Scope and evidence

This CPU-only review began 2026-12-17 local time. It inspected the frozen protocol, generated operands and existing raw device records. A prior independent reviewer inspected the fragment mapping and wrote a second raw-word checker. I reran that checker, recomputed the arithmetic model comparisons separately, and checked the closest publications. Hardware reproduction here refers to the coordinator's separate processes on the same RTX 5060 Laptop GPU. The review itself launched no GPU work.

At the original audit, the workspace baseline was Git commit `c8aea1a7a4cd7a3f253815f9b84308055984d1d9`. Managed permissions denied staging at that time. The research was subsequently checkpointed at `9f6fa01` and is included in `00b245c`. The protocol, probe and analyzer match all three hashes saved in the confirmation freeze. All four C1 watchdog records report the frozen probe hash. The two confirmation watchdog records show different UTC starts, `16:14:03.476631` and `16:14:22.276854` on 2026-12-16. The two numerical files have the same SHA-256, `231ef1629f8c46d150ddbe08cea0166b4c782054fef595ed28eff296504e2ac4`. Differing watchdog records and fresh output paths support separate execution. The numerical artifacts are deterministic and omit timestamps. [Freeze](../research/C1_CONFIRMATION_FREEZE.md) · [Raw-word checker](../experiments/sparse_mma_review/check_raw.py) · [First](../results/raw/watchdog-c1-confirm-01.json) and [second watchdog records](../results/raw/watchdog-c1-confirm-02.json)

For the C1 smoke, pilot and two confirmations, all watchdogs completed with exit code zero and no surviving job processes. GPU temperature was sampled at 41–43 °C across the four runs. AC was recorded and thermal counters stayed fixed. Minimum reported free device memory was 4,460 MiB, and the largest explicit C1 allocation was 689,920 bytes. CUDA and DXGI LUIDs matched, with a separately recorded device-removal monitor. CPU temperature was unavailable. This record supports the watched intervals and recorded faults. It cannot measure an event outside the observer's coverage or qualify every kind of GPU engine fault. [Watchdog validation](../experiments/watchdog/validation.md) · [Reset monitor scope](../experiments/reset_monitor/README.md)

## C1 arithmetic

The independent raw checker uses the encoded binary32 words and signed dyadic references derived from case identities. It repeats the counts without importing the probe or the primary analyzer. All five smoke controls and all four mapping controls per other process passed.

| Numerical result | Pilot, 80 numerical tiles | Frozen confirmation, 94 numerical tiles |
| --- | ---: | ---: |
| Sparse and compact dense agree bitwise | 80 | 94 |
| Sparse and exact rational reference agree | 48 | 74 |
| Sparse and low-then-high dense agree | 64 | 75 |
| Sparse and high-then-low dense agree | 64 | 75 |
| Low-then-high and high-then-low dense differ | 32 | 38 |
| At least two numerical references differ | 48 | 46 |
| Sparse and compact dense agree within differing-reference subset | 48 | 46 |

Confirmation also found agreement in all 12 matched mask pairs and all 12 matched metadata-selector pairs for each final path. The repeat reproduced all 75,008 output words including intermediate dense results and exact controls. Tile coordinates repeat the same calculation in the numerical cases. The corpus is directed and multiple cases share arithmetic. These counts document the tested coverage and have no sampling-error interpretation for other inputs, GPUs or driver versions. The separate replay checks reproducibility for the same inputs.

All 20 held-out disagreements with the exact result were positive zero instead of a signed `2^-27`. In the same input scale class, both single-instruction paths retained all tested `2^-25` residuals and dropped the pilot's `2^-26` residuals. The low-then-high and high-then-low controls introduce an intermediate binary32 result by design, so their differences establish an instruction-boundary consequence for these programs. They do not identify the internal grouping of the sparse instruction. [Pilot raw words](../results/raw/c1-pilot-01.json) · [Confirmation raw words](../results/raw/c1-confirm-01.json)

A concrete case is `mask02-small4-large26-p27-pos-m1-sel0`. The exact output is `0x32000000`, or `2^-27`. Sparse, compact dense and low-then-high return `0x00000000`. High-then-low returns `0x32000000` because the high half cancels the ±1 terms before the small product enters the low half. For the same positions with residual `3 × 2^-25`, sparse and compact both return the exact word `0x33c00000`. The low-half intermediate is `0x3f800000`, or 1, whereas rounding the exact intermediate to nearest would give `0x3f800001`.

The published dense model evaluated with 25 fractional alignment bits and rounding toward zero at FP32 output matches all five dense outputs in all 80 pilot and 94 confirmation numerical tiles. A CPU sensitivity check tested fixed whole-dot-product alignment widths of 23–28 bits, retaining each signed term toward zero on that grid, then rounding results either toward zero or to nearest-even. The sparse pilot and confirmation both match 25 bits with either final rounding rule. The confirmation lacks `2^-26` cases and also matches 26 bits in isolation. In the pilot, 26 bits fits 64 of 80 sparse results. The 25-bit nearest-even model fits every sparse result but misses the two held-out dense cases that use `3 × 2^-25`. Thus the combined corpus constrains an effective alignment model within this candidate family. Sparse final output rounding, implementation topology and unique bit-accurate models remain unverified. [Dense model and RTX Blackwell test scope](https://arxiv.org/html/2511.10909v3)

The post-pilot 16-product extension yielded bitwise sparse–compact agreement on all 96 numerical tiles, with all four exact mapping controls passing. Its selected products are all active. For both single instructions, five of the six families produced positive zero across every variant. The sixth produced 1 in place of the exact `1 − 2^-24`. The four fixed permutations give the same words within each of the 24 comparable groups, while both sequential dense orders can change under permutation. The extension repeat had the same 76,544 output words and the same raw SHA-256, `efb2937b219465e0bb347a7956b3c33505f50dee313316c222977429127fc72c`. Separate watchdog starts at `19:39:29.232355` and `19:42:16.378940` UTC on 2026-12-16 corroborate the fresh processes. The extension is exploratory and the claim spans its six fixed families and tested reduction orders. [Extension protocol](../experiments/sparse_mma_extension/PROTOCOL.md) · [First raw record](../results/raw/c1-extension-01.json) · [Second raw record](../results/raw/c1-extension-02.json)

## Prior art and claim classification

- **Supported.** On this RTX 5060 Laptop GPU and driver, the tested `mma.sp::ordered_metadata` FP16-to-FP32 K32 path has the same cancellation outputs as its one-instruction compact dense K16 control. The sparse and compact paths share the observed loss of small residuals. The result covers the specific legal masks, selectors, finite input families, instructions and one platform in the archived runs.
- **Contradicted on these vectors.** Bitwise interchangeability with either of the specific two-instruction dense half sequences. Those sequences differ on 38 held-out tiles, and each separately differs from the sparse instruction on 19.
- **Tentative.** Effective behavior resembling the published dense truncated-dot-product model for sparse FP16 cancellation. It is an empirical correspondence among tested inputs.
- **Unverified.** An exact mobile-versus-desktop hardware distinction, a performance difference, a library-level result, behavior with nonfinite or subnormal operands, and the identity of the JIT-generated machine instructions or physical datapath. The environment used Driver API JIT of saved PTX and had no discovered disassembler. It exposes the executed PTX paths and output words.

Sun et al. compare the closely corresponding sparse K32 and dense K16 pair on Ampere and report timing. Xie et al. describe RTX PRO 6000 Blackwell and report directed dense cancellation and an arithmetic model. CUTLASS exposes the exact sparse opcode, and NVIDIA's ISA documents layout and legal metadata while leaving accumulation order and rounding unspecified. The indexed sources and this review did not locate the particular sparse-versus-compacted dense cancellation comparison on the 5060 Laptop. No publication priority or uniqueness follows from that search. The practical result is a reproducible check for replacing one mathematical formulation with another in an identical-input tile. [Sun et al., §6](https://arxiv.org/pdf/2206.02874#page=8) · [Xie et al., §§III–V](https://arxiv.org/html/2511.10909v3) · [NVIDIA PTX ISA](https://docs.nvidia.com/cuda/archive/13.2.0/parallel-thread-execution/index.html#warp-level-matrix-instructions-mma-sp) · [CUTLASS wrapper](https://github.com/NVIDIA/cutlass/blob/main/include/cutlass/arch/mma_sparse_sm80.h)

```powershell
python -I -B experiments/sparse_mma_review/check_raw.py
python -I -B experiments/sparse_mma_extension/extension.py analyze --input results/raw/c1-extension-01.json
python -I -B experiments/sparse_mma_extension/extension.py analyze --input results/raw/c1-extension-02.json
```

## M1 cache replay

The no-replay scan at zero and 24 MiB pressure had near-zero normal-minus-last differences, while the 40 and 64 MiB calibrations showed a separation near 545 cycles per dependent load. The fresh four-block calibration at 40 MiB reproduced the direction and passed the frozen sensitivity gate. The observed device reported 32 MiB L2. This establishes sensitivity to the initial eviction hint in this assay. The coarse set of pressure sizes only locates the contrast to the tested pressures. The latency of the pointer chase includes loop overhead and does not directly measure cache hit rates. [Replay freeze](../research/M1_REPLAY_FREEZE.md) · [40 MiB repeated calibration](../results/raw/m1-cal-05-repeat.jsonl)

The independent recomputation took the difference between normal and last initial labels within each replay path, then subtracted the LDG difference from the async difference. The table shows within-process medians over the four randomized blocks of each fresh run. Values are `clock64` cycles per completed dependent load. Every replay record passed the checksum and chase endpoint controls, and all replay and control probes reported SM ID 0.

| Process | Hot region | Default interaction | Explicit normal interaction | Explicit unchanged interaction |
| --- | ---: | ---: | ---: | ---: |
| Replay pilot | 1 MiB | +0.48 | +62.86 | +0.27 |
| 01 | 1 MiB | −96.95 | −484.54 | −1,048.70 |
| 02 | 1 MiB | +363.52 | −368.85 | −922.38 |
| 03 | 1 MiB | −8.29 | −222.69 | +2.39 |
| 04 | 3 MiB | +40.67 | −187.91 | +380.36 |

- **Supported.** The assay has an eviction-priority-sensitive latency regime at the selected pressure. As a descriptive check across all 16 blocks, a rank separator halfway between each process's median warm and pressured reference puts default replay after last-labeled warming on the warm side in 11 of 16 LDG and 13 of 16 async observations. Explicit unchanged gives 12 of 16 and 9 of 16. Explicit normal after last-labeled warming gives 0 of 16 for either path, as does any replay after normal-labeled warming. This post-hoc grouping retains all observations and describes a pattern in both paths.
- **Contradicted in replication.** The pilot's positive explicit-normal interaction missed the frozen prediction of a process median above +25 cycles per load in all three 1 MiB runs. All three medians were negative. The 3 MiB run also had a negative median. This pattern leaves an unexplained exploratory asymmetry rather than evidence of a separately validated negative-direction mechanism.
- **Inconclusive.** The default interaction and a practically small default-path difference. The 1 MiB replications vary in sign, and two are outside the frozen ±25 cycles per load margin. There are three 1 MiB process units, with each seed and offset paired to its process.

The timer-tick version of each frozen replay interaction has the same sign as its process median in cycles. Nevertheless, the observed cycle-to-tick ratio spanned approximately 1.76–2.82, and some pressured or replay trials were substantially slower than other trials in their own condition. Warm references remained near 341 cycles per load. Neither timing counter identifies when the GPU was stalled, preempted, servicing cache misses or operating under different conditions. The tested SM, laptop display activity, cache and memory address mapping, and differences in replay scheduling can limit the interpretation. The available telemetry cannot isolate these mechanisms. PTX describes cache hints as advisory. NVIDIA separately documents hit-policy classes and a normal-demote profiling class. The current experiment's matching checksums establish payload correctness and do not establish the runtime eviction-policy encoding or observed cache state. [PTX cache hints](https://docs.nvidia.com/cuda/archive/11.4.4/parallel-thread-execution/index.html#data-movement-and-conversion-instructions-ld) · [NVIDIA L2 policy metrics](https://docs.nvidia.com/nsight-compute/ProfilingGuide/#l2-cache-eviction-policies)

The closely related CUDA access-policy window uses an explicit persisting set-aside and supports resetting preferential retention via a normal property. That documented effect and the independent L40 behavior bound any interpretation of a retention finding. This experiment uses per-instruction hints and a matched source-byte comparison. Its value is the measured operating regime and the result of the prespecified contrast on this machine. [CUDA L2 control](https://docs.nvidia.com/cuda/cuda-programming-guide/04-special-topics/l2-cache-control.html#l2-access-properties) · [Memory prior-art review](../research/discovery-memory.md)

The four replay watchdogs completed in 6.109–7.266 s with an observed temperature span of 50–52 °C, saved monitor identities, and no observed thermal fault, reset, or lingering worker. Direct comparison of payload and observer adapter identifiers corroborates the matched device. The raw replay files retain timed outliers instead of excluding them. [Replay 01](../results/raw/m1-replay-01.jsonl) · [Replay 02](../results/raw/m1-replay-02.jsonl) · [Replay 03](../results/raw/m1-replay-03.jsonl) · [Replay 04](../results/raw/m1-replay-04.jsonl)

```powershell
python -I -B experiments/l2_priority/analyze.py results/raw/m1-cal-05-repeat.jsonl results/raw/m1-replay-pilot.jsonl results/raw/m1-replay-01.jsonl results/raw/m1-replay-02.jsonl results/raw/m1-replay-03.jsonl results/raw/m1-replay-04.jsonl
```
