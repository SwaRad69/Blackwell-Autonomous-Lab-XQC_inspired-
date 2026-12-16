# First CUDA smoke test

The first kernel uses one block, one thread, two four-byte device allocations, one integer load, one add and one integer store. The process checks the exact result `42` for input `41`. Context startup, driver JIT, transfers, launch, synchronization and teardown occur inside the guarded job. A successful smoke validates the execution path for this finite workload.

## CPU-only check

```powershell
python -I -B experiments/smoke/run.py --help
```

The guarded child requires the watchdog marker and disables CUDA's disk JIT cache. The host selects the single exact NVIDIA device name and compute capability 12.0. Explicit device allocation never exceeds 70% of available device memory at startup or 256 MiB, whichever is smaller. Before allocating, the host checks the request against fresh free memory. The smoke test allocates eight bytes of payload, with additional CUDA context and module overhead. The supervisor's preflight budget accounts conservatively for that overhead.

## Hardware entry point

Follow the [watchdog workflow](../watchdog/README.md) and `AGENTS.md`. Once the coordinator validates live reset observation and the physical setup, the guarded child command takes an exclusive new raw artifact path:

```text
<absolute-python-exe> -I -B experiments/smoke/run.py --output results/raw/smoke-01.json
```

The initial supervisor deadline is 30 seconds including process startup. Preserve the child's JSON and supervisor telemetry together. A failed, aborted, or missing supervisor record invalidates the associated experiment result.

The loader uses the Windows NVIDIA driver and handwritten PTX. [CUDA module loading](https://docs.nvidia.com/cuda/cuda-driver-api/cuda_driver_api/group__CUDA__MODULE.html) · [CUDA disk cache controls](https://docs.nvidia.com/cuda/cuda-programming-guide/05-appendices/environment-variables.html#cuda-cache-disable)
