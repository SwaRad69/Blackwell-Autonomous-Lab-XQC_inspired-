# Stage 00 readiness report

**Autonomous research is blocked in this session.** Its permission profile allows unrestricted filesystem access and shell networking. The project calls for workspace isolation and offline commands. CPU-only discovery can proceed after the effective permissions are verified and the user releases the Stage 01 gate. GPU work also requires an accessible CUDA toolchain, reliable monitoring, and a tested watchdog. This audit used read-only telemetry and performed zero CUDA compilations and zero GPU workload launches.

## Effective settings

| Item | Project configuration | Verified in this session |
| --- | --- | --- |
| Model and reasoning effort | The README suggests GPT-6.2 Sol High. The project and specialist TOML files omit model and effort overrides. | The coordinator identifies as GPT-6-based Codex. Its exact active model ID and effort were unavailable to the audit. The subagent model catalog includes `gpt-6.2-sol` with `high`. Normal launches in this session inherit the coordinator model and effort. |
| Subagents | Six project roles and a concurrency limit of six spawned threads. | All six roles appear in the runtime spawn tool. The live limit is seven total slots including the coordinator, leaving six worker slots. Only the coordinator was active. Child startup was untested. |
| Skills | Seven project `SKILL.md` files. | All seven appear in the active catalog and passed front-matter checks. |
| Web search | `web_search = "indexed"` is supported by the current Codex schema. | Built-in search returned public configuration and vendor documentation. Its effective mode was unavailable to the audit. |
| Sandbox and approval | `workspace-write`, `approval_policy = "never"`, shell networking off. | The runtime reports `danger-full-access`, a disabled permission profile, enabled shell networking, and approvals `never`. The approval setting matches. The filesystem and network policies differ. A disposable write/read/cleanup probe inside `state/` passed. |
| Windows shell | `allow_login_shell = false` and `features.prefer_mxc = true`. | Explicit non-login PowerShell execution worked. Enforcement of the login-shell restriction, availability of MXC and the effective trust or override layer were unverified. |

The project TOML and all six role TOMLs parsed. The project settings match the current public schema. Use the client's active session settings or CLI `/status` to record the selected model and effort, and CLI `/debug-config` to identify the layers that determine the policy in a new local workspace session. [Codex configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference), [configuration precedence](https://learn.chatgpt.com/docs/config-file/config-basic), [Windows sandbox](https://learn.chatgpt.com/docs/windows/windows-sandbox), [subagents](https://learn.chatgpt.com/docs/agent-configuration/subagents).

Reviewed all seven skills (`autonomy-audit`, `experiment-analysis`, `gpu-microbenchmark-design`, `literature-and-novelty`, `reproducibility-audit`, `research-swarm`, and `safe-gpu-execution`) and all six registered roles (`architecture_scout`, `data_analyst`, `experiment_engineer`, `independent_auditor`, `literature_scout`, and `novelty_reviewer`). All skills named in role manifests exist. The execution skill requires Stage 02 for GPU launches, while the Stage 03 prompt contemplates gated GPU reproduction. Owner review is needed before a Stage 03 hardware rerun. CPU-only verification remains available.

At the time of the Stage 00 probes, the workspace was under OneDrive and had no Git checkout. The starter instructions recommended a local directory outside OneDrive and assigned reference checkout setup to the user. Sync settings were outside the audit. `references/prior-work` was absent, leaving the expected Stage 01 overlap review pending. See the [current checkpoint](../state/STATUS.md) for subsequent Git setup.

## Windows and CUDA inventory

| Component | Observed |
| --- | --- |
| OS and shell | Windows 11 Home Insider Preview Single Language, build `26320` (`10.0.26320`). Windows PowerShell `5.1.26100.10270`, running without elevation. |
| Software | Python `3.12.7`, Git `2.55.0.windows.3`, `nvidia-smi` `617.71`. |
| GPU and driver | RTX 5060 Laptop GPU, compute capability `12.0`, driver `617.71`, WDDM, display active. The CUDA driver DLL is present. NVIDIA reports CUDA UMD `13.4`, which indicates the latest CUDA version supported by the installed driver. |
| Toolkit and host compiler | `nvcc` and `cl` were absent from command discovery, `CUDA_PATH` was unset, and the standard CUDA toolkit directory and `vswhere` executable were absent. `cmake`, `ninja`, `compute-sanitizer`, `nsys`, and `ncu` were also absent from command discovery. A nonstandard installation remains possible. |
| Telemetry | GPU temperature, utilization, performance state, graphics and memory clocks, power, and device-level memory were readable. Both thermal slowdown flags were inactive at the time of query. WDDM returned `N/A` for per-process VRAM. The ACPI temperature query returned `Access denied`, so CPU temperature remains unverified. |

The host can query the GPU and its driver. CUDA context creation, kernel execution, and driver access in the intended restricted session remain unverified. Once a toolchain is located or reviewed, verify the supported CUDA/MSVC pairing and `nvcc -V` in the intended session. [NVIDIA `nvidia-smi` documentation](https://docs.nvidia.com/deploy/nvidia-smi/), [CUDA installation guide for Windows](https://docs.nvidia.com/cuda/cuda-installation-guide-microsoft-windows/).

| Local sample on 2026-12-16 (UTC+05:30) | Temp | Utilization | P-state | Power | Graphics / memory clocks | Total / free VRAM |
| --- | ---: | ---: | --- | ---: | ---: | ---: |
| 21:15:50 | 43 °C | 7% | P5 | 6.16 W | 615 / 810 MHz | 8151 / 4604 MiB |
| 21:16:37 | 44 °C | 0% | P8 | 4.96 W | 217 / 405 MHz | 8151 / 4603 MiB |

These were no-load samples with the desktop active. Recheck free memory immediately before a launch. The queries used `nvidia-smi --query-gpu` with CSV output and `nvidia-smi -q -d PERFORMANCE,TEMPERATURE`. The audit left polling, stale-sensor detection and reset observation untested.

## Remaining gates

1. **Stage 01.** Review this report and confirm workspace isolation, disabled shell networking and approvals `never` in a local session. Use disposable fixtures within the authorized workspace for write probes. Record the model, reasoning effort and web-search mode, review prior-work availability, and obtain explicit Stage 01 authorization. CUDA tooling is unnecessary for CPU-only discovery.
2. **Stage 02 containment.** The project contains no watchdog. Under the intended sandbox, verify a supported CUDA toolchain and repeated idle telemetry. Use an independent supervisor and consider a Windows Job Object with kill-on-close and no breakaway. Enroll a harmless dummy process before it runs. Have it spawn a child and grandchild that sleep. Verify that a short timeout, supervisor exit and a parent exiting while a descendant lingers each leave no surviving process. Verify that launch or job-assignment failure prevents execution, that the normal completion control preserves its exit status, and that the queue refuses a second concurrent launch. Record exit evidence and elapsed times. [Microsoft Windows Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects).
3. **Stage 02 fail-closed telemetry.** Test the dummy tree with injected samples immediately below and at each configured temperature threshold, including CPU if that channel is enabled. Inject missing, stale, malformed or delayed samples, a failed or hung reader, thermal throttling, and simulated reset and instability events. Verify each fault produces the intended stop reason, terminates any running dummy tree within the test bound, and blocks startup while required telemetry is invalid.
4. **First hardware gate.** Verify user presence, stock settings, ventilation, AC power, no competing GPU-heavy jobs, fresh available VRAM, and GPU at or below 60 °C. Apply the charter's initial 30 s wall-time limit including startup, 70% limit on currently available VRAM, 80 °C GPU ceiling, and 90 °C CPU ceiling if monitored, subject to any lower documented device limits. The coordinator gates a single bounded correctness smoke test. The dummy tests and hardware gate remain pending.
