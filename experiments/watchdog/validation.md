# Windows watchdog validation

2026-12-16. Restricted Windows session and Python 3.12.7. No CUDA calls, GPU workload, or intentional reset.

Command from repository root

```powershell
python -B experiments/watchdog/test_watchdog.py
```

Observed `Ran 12 tests in 37.895s`, exit code 0.

| Test | Evidence |
| --- | --- |
| Positive control | Normal completion, exit code 0, no active processes afterward |
| Wall limit | 2.6 s workload limit, 3.359 s total including preflight, root/child/grandchild terminated |
| Supervisor killed | All three already-open process handles signaled after watchdog kill, within a 15.625 ms monotonic-clock tick |
| Enrollment denied | Invalid Job handle prevented process creation; no dummy marker |
| Queue already held | Second watchdog attempt refused before creation; no dummy marker |
| Root failure / early exit | Codes 9 and 0 respectively captured; both trees cleaned up |
| Operator interrupt | Simulated Ctrl+C abort reached the same cleanup path |
| Unsafe preflight | Cooling, GPU/CPU ceilings, GPU operating margin, malformed or missing CPU sample, AC loss, stale source timestamp, excessive allocation declaration prevented launch |
| In-run thermal, reset, and telemetry faults | Each expected reason was reported, Job active count reached zero, dummy tree exited. Faults checked in the table below |
| Alternative reset source integration | A simulated unready monitor prevented process creation and a simulated in-run monitor failure terminated the dummy tree |

| In-run injection | End-to-end duration (s), including preflight |
| --- | ---: |
| GPU reaches 80 °C | 1.438 |
| CPU reaches 90 °C | 1.453 |
| Thermal throttling flag | 1.438 |
| Thermal counter advances | 1.453 |
| Driver reset indication | 1.453 |
| Display instability indication | 1.438 |
| NVIDIA recovery action | 1.438 |
| Reader error | 1.469 |
| Reader hangs | 4.093 |
| Reader delayed | 3.234 |
| Stale source timestamp | 1.422 |
| Device memory decline crosses policy bound | 1.438 |

The durations include fixture polling and the supervisor's bounded join of the telemetry reader after terminating the workload. Job termination and cleanup were reported as 0.000 s, within the 15.625 ms resolution of Python 3.12's Windows monotonic clock. Active Job accounting can reach zero before the process handle signals, so post-termination PID checks wait up to 750 ms. The hard-supervisor-stop test opens the handles before termination to tie the observations directly to the three fixture processes.

The first suite iteration matched expected failure reasons but counted one more process in Windows Job accounting than the fixture explicitly launched (total 2 for the single-process control, 4 for the three-process tree). Job accounting includes all processes enrolled by Windows and the test did not attribute the extra one. Tests now check that the expected number of processes were enrolled at minimum, that active count returns to zero, and that the fixture PIDs have terminated. A subsequent iteration exposed the brief delay between zero active accounting and the process-handle signal and was corrected by the bounded wait described above.

Real no-load preflight aborted before any process was enrolled because the Windows System event subscription was denied. A subsequent attended D3D11 device-only preflight reached readiness on the matching CUDA and DXGI adapter and reported valid telemetry after startup. The supervisor's response to a device-removal indication was tested with CPU dummies. No real driver reset was induced and no CPU temperature channel was verified. [Restricted live preflight](preflight-restricted.json), [Attended D3D11 preflight](../../results/raw/watchdog-preflight-01.json).
