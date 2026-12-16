# Research assignments

| Thread | Stage | Scope | Artifact or delivery |
| --- | --- | --- | --- |
| Coordinator | 01–03 | Evidence integration, experimental selection, Driver API host, checkpoints and GPU queue | Shared state, reports, `experiments/cuda_driver.py`, `experiments/smoke/` |
| `cache` | 01 | Cache, memory, asynchronous instruction paths | `research/discovery-memory.md` |
| `math` | 01 | Compute paths, precision, metadata and nearest numerical work | `research/discovery-compute.md` |
| `media` | 01 | Copy engines, application latency, graphics and media | `research/discovery-engines.md` |
| `novelty` | 01 | Independent evidence and counterexamples | `research/discovery-novelty.md` |
| `audit` | 01–03 | No-load readiness, containment and verification audit | Evidence messages to coordinator |
| `watchdog` | 01–02 | Bounded Windows process supervision and dummy validation | `experiments/watchdog/` |

The coordinator owns the experiment queue. Agent preparations and CPU-only tests can run concurrently.

## Completion

All initial assignments closed. The memory scout also implemented the M1 fallback and repaired isolated Python startup. The compute scout implemented the sparse experiment and analyzer, then drafted the multi-term extension. The novelty reviewer independently checked the fragment layout and separately audited original device words and guard data. The readiness auditor implemented the exact-adapter removal observer and its mock tests. The watchdog engineer integrated it, validated the dummy process-tree and fault cases, and exposed per-run timing and identity.

| Thread after resume | Delivered |
| --- | --- |
| `extension_resume` | Completed the exploratory extension protocol and CPU verification under `experiments/sparse_mma_extension/`. |
| `cache_analysis` | Implemented the raw replay analyzer under `experiments/l2_priority/analyze.py` and independently recomputed the frozen interactions. |
| `claim_review` | Audited frozen and exploratory numerical repeats, candidate models, cache controls and close prior art in `reports/verification.md`. |
| Coordinator | Executed the serial guard queue, froze prospective comparisons, verified data and completed reports and the workspace manifest. |
