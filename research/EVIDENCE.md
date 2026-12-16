# Evidence index

The [source register](sources.csv) indexes the closest sources across branches. The discovery notes preserve search terms, additional sources, scope and unresolved overlap.

| Claim under examination | Closest evidence | Open comparison |
| --- | --- | --- |
| C1. Structured sparsity and placement can affect FP16-input, FP32-output arithmetic | Xie et al. fit a dense model on RTX PRO 6000 Blackwell. Rout and Tine test cancellation on RTX 5080 and RTX 4090. Sun et al. cover sparse timing. PTX defines metadata and layouts and leaves order and rounding unspecified. See [compute discovery](discovery-compute.md) and [independent review](discovery-novelty.md). | Exact-bit sparse K32 versus comparable dense K16 controls with legal metadata and held-out placements on the mobile RTX 5060. |
| M1. Prior L2 eviction preference survives different memory paths differently | The RTX 5060 Ti suite measures baseline loads, copy and memory behavior. Alpay and Başaran compare cache locality and demonstrate retention under pressure with a CUDA set-aside on L40. See [memory discovery](discovery-memory.md). | Matched LDG and LDGSTS replay, identical bytes and pressure, with explicit eviction preference and sensitivity controls. |
| E1. First-copy latency depends on idle gap and preceding path | Published inference and clock-history methods, WDDM transfer observations, and reports of slower copies after idle. See [copy, scheduling and media discovery](discovery-engines.md). | Controlled direction and gap differences on this configuration. A measured result would quantify an existing class of effects. |

The `references/prior-work` checkout was absent and its repository could not be opened through the available indexed search path. No sealed prior evaluation was opened. The scope of the novelty search is the accessible public sources listed here.

The [technical report](../reports/TECHNICAL_REPORT.md) and [independent verification](../reports/verification.md) contain the measured dispositions. Sparse and compact dense agree on the held-out and exploratory datasets, including the observed dropped residuals. M1 reproduced the initial priority effect under pressure. Its proposed positive replay interaction failed replication, and the default comparison was inconclusive. The [evidence package](../results/README.md) points to the original records and analysis.
