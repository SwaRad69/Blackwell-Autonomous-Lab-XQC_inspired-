"""Contained device-only Windows worker for asynchronous NVIDIA adapter loss."""

import argparse
import ctypes as ct
from contextlib import ExitStack, contextmanager
from ctypes import wintypes as w
import json
import math
import os
from pathlib import Path
import re
import time
import uuid


ROOT = Path(__file__).resolve().parents[2]
MAX_SECONDS = 30
NVIDIA_VENDOR_ID = 0x10DE
D3D_DRIVER_TYPE_UNKNOWN = 0
D3D11_SDK_VERSION = 7
WAIT_TIMEOUT = 258
ERROR_ALREADY_EXISTS = 183
EVENT_MODIFY_STATE = 0x0002
SYNCHRONIZE = 0x00100000
EVENT_KINDS = ("ready", "removed", "stop")

PVOID = ct.c_void_p
PPOINTER = ct.POINTER(PVOID)
HRESULT = ct.c_long


class Guid(ct.Structure):
    _fields_ = [("data1", w.DWORD), ("data2", w.WORD), ("data3", w.WORD),
                ("data4", ct.c_ubyte * 8)]


class Luid(ct.Structure):
    _fields_ = [("low", w.DWORD), ("high", w.LONG)]


class AdapterDescription(ct.Structure):
    _fields_ = [
        ("name", w.WCHAR * 128), ("vendor_id", w.UINT), ("device_id", w.UINT),
        ("subsystem_id", w.UINT), ("revision", w.UINT),
        ("dedicated_video_memory", ct.c_size_t), ("dedicated_system_memory", ct.c_size_t),
        ("shared_system_memory", ct.c_size_t), ("luid", Luid),
    ]


IID_FACTORY4 = Guid.from_buffer_copy(uuid.UUID("1bc6ea02-ef36-464f-bf0c-21ca39e5168a").bytes_le)
IID_ADAPTER = Guid.from_buffer_copy(uuid.UUID("2411e7e1-12ac-4ccf-bd14-9798e8534dc0").bytes_le)
IID_DEVICE4 = Guid.from_buffer_copy(uuid.UUID("8992ab71-02e6-4b8d-ba48-b056dcda42c4").bytes_le)


def pci_address(text):
    match = re.fullmatch(r"([0-9a-f]{4}|[0-9a-f]{8}):([0-9a-f]{2}):([0-9a-f]{2})\.([0-7])",
                         text.strip().lower())
    if match is None:
        raise ValueError("expected a PCI domain:bus:device.function address")
    domain, bus, device, function = (int(part, 16) for part in match.groups())
    if device > 31:
        raise ValueError("PCI device number exceeds 31")
    return f"{domain:04x}:{bus:02x}:{device:02x}.{function}"


def report_path(text):
    path = Path(text).resolve()
    if path.suffix.lower() != ".json" or not path.is_relative_to(ROOT / "results"):
        raise ValueError("reset monitor report must be a new JSON file under workspace results")
    return path


def event_name(token, kind):
    if re.fullmatch(r"[0-9a-f]{32}", token) is None or kind not in EVENT_KINDS:
        raise ValueError("invalid reset monitor event identifier")
    return rf"Local\BlackwellAutonomousLabReset-{token}-{kind}"


def bind(dll, name, result, *arguments):
    function = getattr(dll, name)
    function.restype = result
    function.argtypes = arguments
    return function


def require_handle(value):
    if not value:
        raise ct.WinError(ct.get_last_error())
    return value


def check_hresult(value, name):
    if value < 0:
        raise RuntimeError(f"{name} failed with HRESULT 0x{value & 0xFFFFFFFF:08X}")


def check_cuda(value, name):
    if value != 0:
        raise RuntimeError(f"{name} failed with CUDA result {value}")


def com_method(interface, index, result, *arguments):
    if not interface:
        raise RuntimeError("missing COM implementation pointer")
    methods = ct.cast(interface, ct.POINTER(ct.POINTER(PVOID))).contents
    return ct.WINFUNCTYPE(result, PVOID, *arguments)(methods[index])


def release(interface):
    if interface:
        com_method(interface, 2, w.ULONG)(interface)


class WindowsEvents:
    def __init__(self):
        kernel = ct.WinDLL("kernel32.dll", use_last_error=True)
        self.create = bind(kernel, "CreateEventW", w.HANDLE, PVOID, w.BOOL, w.BOOL, w.LPCWSTR)
        self.open = bind(kernel, "OpenEventW", w.HANDLE, w.DWORD, w.BOOL, w.LPCWSTR)
        self.close = bind(kernel, "CloseHandle", w.BOOL, w.HANDLE)
        self.signal = bind(kernel, "SetEvent", w.BOOL, w.HANDLE)
        self.wait = bind(kernel, "WaitForMultipleObjects", w.DWORD, w.DWORD,
                         ct.POINTER(w.HANDLE), w.BOOL, w.DWORD)

    @contextmanager
    def named(self, token, *, create):
        handles = {}
        with ExitStack() as cleanup:
            for kind in EVENT_KINDS:
                name = event_name(token, kind)
                if create:
                    ct.set_last_error(0)
                    handle = require_handle(self.create(None, True, False, name))
                    last_error = ct.get_last_error()
                    cleanup.callback(self.close, handle)
                    if last_error == ERROR_ALREADY_EXISTS:
                        raise RuntimeError("reset monitor event name already exists")
                else:
                    handle = require_handle(self.open(SYNCHRONIZE | EVENT_MODIFY_STATE, False, name))
                    cleanup.callback(self.close, handle)
                handles[kind] = handle
            yield handles

    def wait_any(self, handles, milliseconds):
        array = (w.HANDLE * len(handles))(*handles)
        result = self.wait(len(array), array, False, milliseconds)
        if result == WAIT_TIMEOUT:
            return None
        if result >= len(array):
            raise ct.WinError(ct.get_last_error())
        return result

    def set(self, handle):
        require_handle(self.signal(handle))


class WindowsAdapter:
    def __init__(self):
        if ct.sizeof(PVOID) != 8:
            raise RuntimeError("the reset monitor requires a 64-bit Windows Python process")
        system = Path(os.environ["SystemRoot"]) / "System32"
        self.cuda = ct.WinDLL(str(system / "nvcuda.dll"))
        self.d3d = ct.WinDLL(str(system / "d3d11.dll"))
        self.dxgi = ct.WinDLL(str(system / "dxgi.dll"))

    def cuda_identity(self, bdf):
        init = bind(self.cuda, "cuInit", ct.c_int, w.UINT)
        device_by_pci = bind(self.cuda, "cuDeviceGetByPCIBusId", ct.c_int,
                             ct.POINTER(ct.c_int), ct.c_char_p)
        device_pci = bind(self.cuda, "cuDeviceGetPCIBusId", ct.c_int, PVOID, ct.c_int, ct.c_int)
        device_luid = bind(self.cuda, "cuDeviceGetLuid", ct.c_int, PVOID,
                           ct.POINTER(w.UINT), ct.c_int)
        handle = ct.c_int()
        pci_buffer = ct.create_string_buffer(32)
        luid = Luid()
        node = w.UINT()
        check_cuda(init(0), "cuInit")
        check_cuda(device_by_pci(ct.byref(handle), bdf.encode("ascii")), "cuDeviceGetByPCIBusId")
        check_cuda(device_pci(pci_buffer, len(pci_buffer), handle), "cuDeviceGetPCIBusId")
        if pci_address(pci_buffer.value.decode("ascii")) != bdf:
            raise RuntimeError("CUDA returned a different PCI identity")
        check_cuda(device_luid(ct.byref(luid), ct.byref(node), handle), "cuDeviceGetLuid")
        if not (luid.low or luid.high) or node.value.bit_count() != 1:
            raise RuntimeError("CUDA did not report one identifiable WDDM adapter node")
        return luid, node.value

    @contextmanager
    def registered(self, bdf, removed_event):
        luid, node = self.cuda_identity(bdf)
        factory = PVOID()
        adapter = PVOID()
        base_device = PVOID()
        device4 = PVOID()
        description = AdapterDescription()
        create_factory = bind(self.dxgi, "CreateDXGIFactory1", HRESULT, ct.POINTER(Guid), PPOINTER)
        create_device = bind(self.d3d, "D3D11CreateDevice", HRESULT, PVOID, ct.c_int,
                             w.HMODULE, w.UINT, PVOID, w.UINT, w.UINT, PPOINTER, PVOID, PPOINTER)
        with ExitStack() as cleanup:
            check_hresult(create_factory(ct.byref(IID_FACTORY4), ct.byref(factory)), "CreateDXGIFactory1")
            cleanup.callback(release, factory)
            # Windows SDK IDXGIFactory4::EnumAdapterByLuid and IDXGIAdapter::GetDesc.
            find_adapter = com_method(factory, 26, HRESULT, Luid, ct.POINTER(Guid), PPOINTER)
            check_hresult(find_adapter(factory, luid, ct.byref(IID_ADAPTER), ct.byref(adapter)),
                          "IDXGIFactory4::EnumAdapterByLuid")
            cleanup.callback(release, adapter)
            get_desc = com_method(adapter, 8, HRESULT, ct.POINTER(AdapterDescription))
            check_hresult(get_desc(adapter, ct.byref(description)), "IDXGIAdapter::GetDesc")
            if bytes(description.luid) != bytes(luid) or description.vendor_id != NVIDIA_VENDOR_ID:
                raise RuntimeError("DXGI adapter identity did not match the NVIDIA CUDA adapter")
            # No swap chain, immediate context output, resources, or submitted commands.
            check_hresult(create_device(adapter, D3D_DRIVER_TYPE_UNKNOWN, None, 0, None, 0,
                                        D3D11_SDK_VERSION, ct.byref(base_device), None, None),
                          "D3D11CreateDevice")
            cleanup.callback(release, base_device)
            query_interface = com_method(base_device, 0, HRESULT, ct.POINTER(Guid), PPOINTER)
            check_hresult(query_interface(base_device, ct.byref(IID_DEVICE4), ct.byref(device4)),
                          "QueryInterface(ID3D11Device4)")
            cleanup.callback(release, device4)
            register = com_method(device4, 65, HRESULT, w.HANDLE, ct.POINTER(w.DWORD))
            unregister = com_method(device4, 66, None, w.DWORD)
            cookie = w.DWORD()
            check_hresult(register(device4, removed_event, ct.byref(cookie)),
                          "ID3D11Device4::RegisterDeviceRemovedEvent")
            cleanup.callback(unregister, device4, cookie)
            yield {
                "pci_bus_id": bdf, "cuda_luid_bytes": bytes(luid).hex(), "cuda_node_mask": node,
                "dxgi_luid_bytes": bytes(description.luid).hex(), "dxgi_name": description.name,
                "vendor_id": description.vendor_id, "device_id": description.device_id,
                "subsystem_id": description.subsystem_id,
            }


def observe(adapter, events, handles, bdf, deadline, on_ready):
    with adapter.registered(bdf, handles["removed"]) as identity:
        watched = (handles["removed"], handles["stop"])
        before_ready = events.wait_any(watched, 0)
        if before_ready is not None:
            raise RuntimeError("reset monitor signaled removal or stop during startup")
        if time.monotonic() >= deadline:
            raise RuntimeError("reset monitor device registration exceeded its startup budget")
        on_ready(identity)
        events.set(handles["ready"])
        remaining_ms = max(0, math.ceil((deadline - time.monotonic()) * 1000))
        status = events.wait_any(watched, remaining_ms)
        if status == 0:
            return 125
        if status is None:
            return 124
        return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--token", required=True)
    parser.add_argument("--pci-bus-id", required=True)
    parser.add_argument("--seconds", type=float, required=True)
    parser.add_argument("--report", required=True)
    args = parser.parse_args()
    if not 0 < args.seconds <= MAX_SECONDS:
        parser.error("reset monitor lifetime must be positive and at most 30 seconds")
    try:
        event_name(args.token, "ready")
        bdf = pci_address(args.pci_bus_id)
        path = report_path(args.report)
    except ValueError as error:
        parser.error(str(error))
    start = time.monotonic()
    with path.open("x", encoding="utf-8") as report:
        wrote_result = False

        def record(result):
            nonlocal wrote_result
            json.dump({**result, "worker_elapsed_s": time.monotonic() - start}, report, indent=2)
            report.write("\n")
            report.flush()
            wrote_result = True

        try:
            events = WindowsEvents()
            with events.named(args.token, create=False) as handles:
                return observe(WindowsAdapter(), events, handles, bdf, start + args.seconds,
                               lambda identity: record({"status": "ready", **identity}))
        except (OSError, RuntimeError, ValueError) as error:
            if not wrote_result:
                record({"status": "startup-failed", "reason": str(error)})
            return 125


if __name__ == "__main__":
    raise SystemExit(main())
