# Windows adapter removal monitor

The watchdog can start this observer in a separate Windows Job Object. The observer uses a CUDA PCI lookup and `cuDeviceGetLuid` to match the selected NVIDIA GPU with `IDXGIFactory4::EnumAdapterByLuid`. It also verifies the returned DXGI vendor ID and LUID before creating a Direct3D 11 device. It registers a Win32 event for removal of that device. Its CUDA calls are limited to driver initialization and device identity queries. The observer submits no graphics or compute commands and creates no swap chain, shaders, or render resources. [CUDA device management](https://docs.nvidia.com/cuda/cuda-driver-api/cuda_driver_api/group__CUDA__DEVICE.html), [DXGI adapter lookup](https://learn.microsoft.com/en-us/windows/win32/api/dxgi1_4/nf-dxgi1_4-idxgifactory4-enumadapterbyluid), [D3D11 device creation](https://learn.microsoft.com/en-us/windows/win32/api/d3d11/nf-d3d11-d3d11createdevice), [asynchronous device removal](https://learn.microsoft.com/en-us/windows/win32/api/d3d11_4/nf-d3d11_4-id3d11device4-registerdeviceremovedevent).

The parent creates randomly named manual-reset events for readiness, device removal, and clean stop. The worker opens the existing events, writes the matched identity to a new JSON file under `results/`, and then signals readiness. The watchdog checks the device removal event and worker process handle without entering the graphics driver. Monitor startup, report verification, and cleanup share the caller's absolute monotonic deadline. Missing readiness, device removal, worker exit, and expiry all prevent or abort measurement. The observer can attempt a clean stop before the parent terminates its job tree.

The initial integration requires the coordinator's hardware gate. A hardware-backed D3D device can wake the target or consume resources even without submitted commands. Record idle temperature, clocks, device free memory and utilization before and after monitor startup. Hold the observer's presence constant across comparisons. No hardware-backed registration has been validated in the current session.

The event covers the monitored Direct3D device. An adapter-wide WDDM reset generally requires a Direct3D device to be recreated. Per-engine recovery may leave the monitor's device usable, and unaffected packets may be resubmitted. Therefore the experiment's own CUDA errors and independent temperature, recovery-action, and timeout checks are still required. If the display becomes unstable, the operator should abort the watchdog. Testing the monitor uses CPU injection and does not force physical recovery. [WDDM timeout detection and recovery](https://learn.microsoft.com/en-us/windows-hardware/drivers/display/timeout-detection-and-recovery), [per-engine recovery](https://learn.microsoft.com/en-us/windows-hardware/drivers/display/tdr-changes-in-windows-8).

## CPU verification

From the workspace root run the following command. Tests inject worker readiness, monitor death, removal, startup expiry, and mismatched identity. They verify cleanup without loading CUDA or Direct3D.

```powershell
python -B -s -S -m unittest -v experiments.reset_monitor.test_monitor
```
