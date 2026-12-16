# Windows experiment watchdog

The watchdog runs the workload as a separate Windows process. It creates that process suspended and enrolls it atomically in a non-inheritable Job Object with kill-on-close and no breakaway. It checks membership before resuming execution. A named mutex admits one supervisor per Windows session. Microsoft documents the process-creation attribute and inherited Job Object membership. [Process creation attributes](https://learn.microsoft.com/windows/win32/api/processthreadsapi/nf-processthreadsapi-updateprocthreadattribute), [Job Objects](https://learn.microsoft.com/windows/win32/procthread/job-objects).

## No-load diagnostics

```powershell
python -B experiments/watchdog/test_watchdog.py
python -B experiments/watchdog/watchdog.py --preflight --report results/raw/watchdog-preflight.json
```

Use a new report filename for each invocation. The default preflight subscribes to Windows System events for Display event 4101 and NVIDIA driver warnings, errors and critical events. It also requires three consecutive valid read-only NVIDIA telemetry polls while the machine is on AC power and the GPU is at or below 60 °C. An unavailable event subscription aborts preflight. [Windows event subscriptions](https://learn.microsoft.com/windows/win32/api/winevt/nf-winevt-evtsubscribe), [NVIDIA System Management Interface](https://docs.nvidia.com/deploy/nvidia-smi/).

On 2026-12-16 the Windows System subscription returned WinError 5 in the restricted session. The watchdog enrolled zero workload processes and returned exit code 125. The capture is in [preflight-restricted.json](preflight-restricted.json). An independent, no-load `nvidia-smi` observation at local 21:38:54–21:38:56 read 42 °C, 4492 MiB free of 8151 MiB, 45 °C GPU operating margin, 0% utilization, inactive thermal flags, unchanged thermal counters, recovery action `None`, and AC online in all three samples. The CPU ACPI thermal query returned a CIM permission error. These observations establish read-only field availability. The default reset-detection route remains blocked.

## First attended hardware activity

The coordinator reviews the workload bounds and serializes launches. First activity requires a present user, AC power, stock settings, ventilation, no other GPU-heavy processes, and the current readiness review. For the explicit D3D11 route, start with an attended device-only preflight. This creates a D3D11 device and registers for device removal, and counts as the first hardware activity. Its independent monitor must select the adapter that matches the NVIDIA telemetry PCI bus identifier, report readiness, and stay healthy. The coordinator's first attended preflight matched CUDA and DXGI adapter identities, reached monitor readiness in 0.625 s, and recorded 41–42 °C with AC online. [Watchdog preflight](../../results/raw/watchdog-preflight-01.json), [Device monitor report](../../results/raw/reset-monitor-preflight-01.json).

```powershell
python -B experiments/watchdog/watchdog.py --preflight --supervised --seconds 10 `
    --reset-monitor d3d11 --reset-report results/raw/d3d11-device-only.json `
    --report results/raw/watchdog-device-only.json
```

After the attended device-only preflight is verified, pass a reviewed native executable in the workspace or the current Python interpreter with `-I -B` and a workspace script. For the default Windows events route, omit both reset options and verify the prior no-load event subscription. The example paths and buffer bound stand in for coordinator-reviewed experiment parameters.

```powershell
$labPythonExe = (Get-Command python).Source
python -B experiments/watchdog/watchdog.py --supervised --seconds 15 --device-mib 256 `
    --reset-monitor d3d11 --reset-report results/raw/d3d11-smoke.json `
    --report results/raw/watchdog-smoke.json -- $labPythonExe -I -B experiments/<id>/experiment.py
```

The Job process has no window and receives no inherited handles. The experiment saves its own outputs in the workspace. The watchdog sets `CUDA_CACHE_DISABLE=1` and `BLACKWELL_LAB_WATCHDOG=1` only in the workload environment. The D3D11 route also provides the verified adapter identifier in `BLACKWELL_LAB_ADAPTER_LUID` for a cross-check before CUDA context creation. Ctrl+C aborts the watchdog and terminates the workload tree. Use it for display instability or other conditions observed by the attending person.

## Enforced checks and measurement boundaries

- The initial hardware wall budget is at most 30 seconds, including experiment process creation. The D3D11 route includes device monitor startup in that budget. The supervisor checks the clock approximately every 25 ms while the experiment is active. Windows process exit and OS scheduling add termination latency.
- The GPU abort ceiling is 80 °C, with an additional check of the reported operating-limit margin. If a reviewed CPU temperature executable is provided via `--cpu-sensor`, 90 °C is the maximum and CPU telemetry becomes mandatory. Options `--gpu-limit` and `--cpu-limit` permit lower documented device ceilings.
- NVIDIA telemetry is polled from a separate thread so a slow reader cannot stop the workload timer. A timed-out subprocess, invalid row, changed identity, duplicate/old timestamp, missing sample older than 1.5 seconds, active thermal slowdown, changed cumulative thermal counter, lost AC power, recovery request, or reset-monitor failure aborts supervision. The timestamp check identifies failed or stale queries. A sensor internally returning a frozen value under fresh query timestamps would require a separate sensor cross-check.
- The reviewed positive peak allocation declaration must fit within 70% of current free device memory. The watchdog also checks aggregate free device memory while running. WDDM device telemetry cannot attribute usage to the experiment or act as an allocation hard cap. The workload must separately bound each allocation and verify the current free memory before allocating. The declaration needs headroom for context and driver overhead.
- The supervisor treats nonzero exit status, surviving descendants, and Windows API errors as failures. Successful runs preserve root exit code, samples, Windows job census and active count after cleanup. Time offsets are measured from watchdog supervision start with a monotonic clock. Reports identify the entrypoint by workspace-relative path and SHA-256, along with the launcher basename. Experiment arguments belong in the experiment protocol and outputs. All reports created by the CLI are exclusive-create workspace files.
