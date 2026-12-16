# C1 confirmation freeze

Recorded 2026-12-16 at 21:43 local time (UTC+05:30), after inspecting only the pilot and before the confirmation process. Frozen source, methods and prospective cases are in [the protocol](../experiments/sparse_mma/PROTOCOL.md).

The pilot produced 80 of 80 bitwise matches between sparse K32 and compact dense K16, including 48 cases where the prespecified references disagreed. All exact controls passed. The published dense model matched each evaluated dense control. Confirm with all 98 frozen tiles in a fresh process, and preserve every reported bit. The primary comparison is sparse versus compact on the 94 numerical cases. Also report the prespecified matched selector and mask groups, both sequential dense orders, and the exact rational reference. A single reproducible mismatch refutes compact-path equivalence for the tested case. All matches support empirical equivalence over this corpus.

A second fresh process will repeat the entire frozen confirmation payload to test word-for-word reproducibility. Any further experiments are exploratory extensions with their own scope.

| Artifact | SHA-256 |
| --- | --- |
| `experiments/sparse_mma/PROTOCOL.md` | `9e64eb5f56d81d7143be8d4069e8a7fba7c6b057f23f64a5ad34da23d6f1844d` |
| `experiments/sparse_mma/probe.py` | `0ba7262fb55d6d65988a84e59cb9d07e466db7a4db386d8e36065630fedb51b4` |
| `experiments/sparse_mma/analyze.py` | `da193470b9df8b09bff484f933e6a29b1e14f86d4ec9fb0ec02dafd90a0fcfd9` |

Git staging remains denied. The independently recorded hashes and watchdog entry-point fingerprint bind this decision to the workspace revision.
