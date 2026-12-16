"""Small CUDA Driver API host for bounded, watchdog-managed PTX tests."""

import ctypes as ct
import os
from contextlib import ExitStack
from pathlib import Path


device_ptr = ct.c_uint64
EXPECTED_DEVICE = "NVIDIA GeForce RTX 5060 Laptop GPU"
MAX_DEVICE_BYTES = 256 * 1024**2


class CudaError(RuntimeError):
    pass


def create_artifact(path):
    """Open a new workspace raw artifact before starting any workload."""
    workspace = Path(__file__).resolve().parent.parent
    raw = (workspace / "results" / "raw").resolve()
    path = Path(path).resolve()
    if not raw.is_relative_to(workspace) or not path.is_relative_to(raw):
        raise ValueError("Output must be under results/raw")
    return path.open("x", encoding="utf-8", newline="\n")


class Cuda:
    def __init__(self):
        self._cleanup = ExitStack()
        self._allocations = {}
        self.info = {}

    def __enter__(self):
        if os.name != "nt" or ct.sizeof(ct.c_void_p) != 8:
            raise RuntimeError("Requires 64-bit Windows")
        if os.environ.get("BLACKWELL_LAB_WATCHDOG") != "1":
            raise RuntimeError("Launch through the validated lab watchdog")
        if os.environ.get("CUDA_CACHE_DISABLE") != "1":
            raise RuntimeError("Disable the CUDA disk cache in the child environment")
        system_dir = Path(os.environ["SystemRoot"]) / "System32"
        self._dll = ct.WinDLL(str(system_dir / "nvcuda.dll"), winmode=0x800)
        try:
            self._initialize()
        except BaseException as error:
            self._close_after_error(error)
            raise
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        if exc_value is None:
            self._cleanup.close()
        else:
            self._close_after_error(exc_value)

    def _close_after_error(self, primary_error):
        try:
            self._cleanup.close()
        except Exception as cleanup_error:
            primary_error.add_note(f"CUDA cleanup also failed: {cleanup_error}")

    def _bind(self, name, *argtypes):
        fn = getattr(self._dll, name)
        fn.argtypes = argtypes
        fn.restype = ct.c_int
        return fn

    def _error(self, code):
        error_name = ct.c_char_p()
        fn = self._bind("cuGetErrorName", ct.c_int, ct.POINTER(ct.c_char_p))
        if fn(code, ct.byref(error_name)) == 0 and error_name.value is not None:
            return f"{error_name.value.decode('ascii')} ({code})"
        return str(code)

    def _call(self, name, argtypes, *args):
        code = self._bind(name, *argtypes)(*args)
        if code:
            raise CudaError(f"{name}: {self._error(code)}")

    def _initialize(self):
        self._call("cuInit", (ct.c_uint,), 0)
        driver_version = self._scalar("cuDriverGetVersion", ct.c_int)
        device_count = self._scalar("cuDeviceGetCount", ct.c_int)
        devices = []
        for ordinal in range(device_count):
            device = self._scalar("cuDeviceGet", ct.c_int, (ct.c_int,), ordinal)
            name = ct.create_string_buffer(256)
            self._call("cuDeviceGetName", (ct.c_void_p, ct.c_int, ct.c_int),
                       name, len(name), device)
            if name.value.decode("ascii") == EXPECTED_DEVICE:
                devices.append(device)
        if len(devices) != 1:
            raise CudaError(f"Expected one visible {EXPECTED_DEVICE}, got {len(devices)}")
        device = devices[0]
        major = self._device_attribute(device, 75)
        minor = self._device_attribute(device, 76)
        if (major, minor) != (12, 0):
            raise CudaError(f"Expected compute capability 12.0, got {major}.{minor}")
        luid = None
        expected_luid = os.environ.get("BLACKWELL_LAB_ADAPTER_LUID")
        if expected_luid is not None:
            luid_bytes = (ct.c_ubyte * 8)()
            node_mask = ct.c_uint()
            self._call("cuDeviceGetLuid", (ct.c_void_p, ct.POINTER(ct.c_uint), ct.c_int),
                       luid_bytes, ct.byref(node_mask), device)
            luid = bytes(luid_bytes).hex()
            if luid == "0000000000000000" or luid != expected_luid or node_mask.value.bit_count() != 1:
                raise CudaError("CUDA experiment device does not match the reset monitor")

        context = self._scalar("cuDevicePrimaryCtxRetain", ct.c_void_p, (ct.c_int,), device)
        self._cleanup.callback(self._call, "cuDevicePrimaryCtxRelease_v2", (ct.c_int,), device)
        self._call("cuCtxSetCurrent", (ct.c_void_p,), context)
        self._cleanup.callback(self._call, "cuCtxSetCurrent", (ct.c_void_p,), None)
        free, total = self._memory()
        self._allocation_limit = min(MAX_DEVICE_BYTES, free * 7 // 10)
        self.info = {
            "device": EXPECTED_DEVICE,
            "compute_capability": [major, minor],
            "driver_api_version": driver_version,
            "l2_bytes": self._device_attribute(device, 38),
            "multiprocessor_count": self._device_attribute(device, 16),
            "device_free_bytes_at_start": free,
            "device_total_bytes": total,
            "device_allocation_limit_bytes": self._allocation_limit,
        }
        if luid is not None:
            self.info["adapter_luid_bytes"] = luid

    def _scalar(self, name, result_type, argtypes=(), *args):
        result = result_type()
        self._call(name, (ct.POINTER(result_type), *argtypes), ct.byref(result), *args)
        return result.value

    def _device_attribute(self, device, attribute):
        return self._scalar("cuDeviceGetAttribute", ct.c_int, (ct.c_int, ct.c_int),
                            attribute, device)

    def _memory(self):
        free = ct.c_size_t()
        total = ct.c_size_t()
        self._call("cuMemGetInfo_v2", (ct.POINTER(ct.c_size_t), ct.POINTER(ct.c_size_t)),
                   ct.byref(free), ct.byref(total))
        return free.value, total.value

    def allocate(self, n):
        free_now, _ = self._memory()
        running_total = sum(self._allocations.values()) + n
        if n <= 0 or n > free_now * 7 // 10 or running_total > self._allocation_limit:
            raise ValueError(f"Allocation exceeds the current lab limit: {n} bytes")
        ptr = self._scalar("cuMemAlloc_v2", device_ptr, (ct.c_size_t,), n)
        self._allocations[ptr] = n
        self._cleanup.callback(self._call, "cuMemFree_v2", (device_ptr,), ptr)
        return ptr

    def _check_range(self, ptr, n):
        if n <= 0 or not any(base <= ptr and ptr + n <= base + size
                             for base, size in self._allocations.items()):
            raise ValueError("Copy range falls outside a live device allocation")

    def write(self, ptr, data):
        self._check_range(ptr, len(data))
        host = ct.create_string_buffer(data, len(data))
        self._call("cuMemcpyHtoD_v2", (device_ptr, ct.c_void_p, ct.c_size_t),
                   ptr, host, len(data))

    def read(self, ptr, n):
        self._check_range(ptr, n)
        host = ct.create_string_buffer(n)
        self._call("cuMemcpyDtoH_v2", (ct.c_void_p, device_ptr, ct.c_size_t), host, ptr, n)
        return host.raw

    def load(self, ptx):
        module = ct.c_void_p()
        source = ct.create_string_buffer(ptx.encode("ascii"))
        error_log = ct.create_string_buffer(8192)
        options = (ct.c_int * 2)(5, 6)
        values = (ct.c_void_p * 2)(ct.addressof(error_log), len(error_log))
        fn = self._bind("cuModuleLoadDataEx", ct.POINTER(ct.c_void_p), ct.c_void_p,
                        ct.c_uint, ct.POINTER(ct.c_int), ct.POINTER(ct.c_void_p))
        code = fn(ct.byref(module), source, len(options), options, values)
        if code:
            log = error_log.value.decode("utf-8", errors="replace").strip()
            raise CudaError(f"cuModuleLoadDataEx: {self._error(code)}\n{log}")
        self._cleanup.callback(self._call, "cuModuleUnload", (ct.c_void_p,), module)
        return module

    def function(self, module, name):
        return self._scalar("cuModuleGetFunction", ct.c_void_p, (ct.c_void_p, ct.c_char_p),
                            module, name.encode("ascii"))

    def launch(self, fn, grid, block, args):
        if not (1 <= grid <= 4096 and 1 <= block <= 256):
            raise ValueError("Launch dimensions exceed the lab bounds")
        parameters = (ct.c_void_p * len(args))(*(ct.addressof(arg) for arg in args))
        signature = (ct.c_void_p, *((ct.c_uint,) * 7), ct.c_void_p,
                     ct.POINTER(ct.c_void_p), ct.c_void_p)
        self._call("cuLaunchKernel", signature, fn, grid, 1, 1, block, 1, 1, 0,
                   None, parameters, None)

    def synchronize(self):
        self._call("cuCtxSynchronize", ())
