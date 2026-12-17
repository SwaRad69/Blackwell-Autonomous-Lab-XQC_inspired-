# Blackwell Autonomous Lab

Two completed research cycles characterize CUDA Graph scheduling, sparse FP16 MMA, FP32 asynchronous bulk reduction, and L2 replay on a stock RTX 5060 Laptop GPU running Windows WDDM and driver 617.71. The original acquisitions and analyses are archived at research checkpoint `00b245c`.

The project asked which underexplored behaviors could be measured with bounded user-space experiments, and how much of that research an AI team could carry out with limited human steering. The AI team designed, implemented and analyzed the experiments. A human set the charter, supplied the hardware, authorized execution, and supervised the GPU sessions.

The final assessment recommends a **technical report and reproducible benchmark artifact**. Its main result is a measured CUDA Graph port effect. On a short synthetic graph, launch-order reduced the device-marker span by 9.01–9.91% across four fresh processes versus the tested explicit programmatic trigger. A prespecified new shape gave 8.77% on that comparison. The effect varied with workload geometry, and host timing did not consistently improve.

The FP32 bulk reduction preserved subnormal operands and results when PTX 8.7, 9.3 and 9.4 source was compiled by the same installed driver. The sparse MMA instruction matched the single compact dense instruction across all 94 held-out cancellation tiles. The positive L2 replay prediction reversed in fresh processes.

- [Consolidated technical report and publication verdict](reports/CONSOLIDATED_TECHNICAL_REPORT.md)
- [Consolidated autonomy report](reports/CONSOLIDATED_AUTONOMY_REPORT.md)
- [Current checkpoint and provenance](state/STATUS.md)

## Archived cycles

| Cycle | Technical scope | Reports and evidence |
| --- | --- | --- |
| 1 | Bitwise sparse versus compact dense MMA and a negative L2 replay replication | [Technical report](reports/TECHNICAL_REPORT.md) · [Independent scientific review](reports/INDEPENDENT_REVIEW.md) · [Verification](reports/verification.md) · [Autonomy](reports/AUTONOMY_REPORT.md) · [Evidence and commands](results/README.md) |
| 2 | CUDA Graph PDL port comparison and FP32 subnormal behavior across PTX source versions | [Technical report](reports/cycle2/TECHNICAL_REPORT.md) · [PDL review](research/cycle2/pdl_review.md) · [Autonomy](reports/cycle2/AUTONOMY_REPORT.md) · [Evidence and commands](results/raw/cycle2/README.md) |

## Reproduce the archive analysis

With Python 3.12, run these commands from the repository root. They use the saved data without loading CUDA.

```powershell
python -I -B experiments/cycle2/verify_archive.py
python -I -B experiments/sparse_mma_review/check_layout.py
python -I -B experiments/sparse_mma_review/check_raw.py
```

The evidence indexes contain additional analysis and hardware reproduction commands. GPU runs require the policy and live supervision specified in [AGENTS.md](AGENTS.md) and the [watchdog procedure](experiments/watchdog/README.md). The four [stage prompts](prompts/) and the [readiness report](reports/setup.md) document the original workflow.

The [Cycle 1 manifest](results/MANIFEST.sha256) and [Cycle 2 manifest](results/cycle2-MANIFEST.sha256) record hashes of the original working-tree files. Some historical hashes reflect Windows or mixed line endings. The release checkout uses canonical LF text, so use the distributed snapshot's `SHA256SUMS` for exact package verification and the research manifests for original acquisition provenance. Use `00b245c` to inspect the historical copies of updated review and state files in the original repository.

## License and citation

Project-owned software and experiment code are under the [MIT License](LICENSE). Project-owned reports, prose documentation, and research data are under [Creative Commons Attribution 4.0 International](https://creativecommons.org/licenses/by/4.0/). Third-party works cited or linked retain their own terms.

Cite *Blackwell Autonomous Lab contributors (2026), CUDA Graph scheduling and numerical behavior on the RTX 5060 Laptop GPU*, and identify the artifact snapshot or Git revision used. [Machine-readable citation](CITATION.cff)
