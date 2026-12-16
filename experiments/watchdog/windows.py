"""Minimal Windows process containment and read-only status bindings."""

import ctypes as ct
import subprocess
import time
from contextlib import contextmanager
from ctypes import wintypes as w


def bind(dll, name, result, *arguments):
    function = getattr(dll, name)
    function.restype = result
    function.argtypes = arguments
    return function


class BasicLimits(ct.Structure):
    _fields_ = [
        ("process_time", ct.c_longlong), ("job_time", ct.c_longlong),
        ("flags", w.DWORD), ("min_working_set", ct.c_size_t),
        ("max_working_set", ct.c_size_t), ("active_limit", w.DWORD),
        ("affinity", ct.c_size_t), ("priority_class", w.DWORD),
        ("scheduling_class", w.DWORD),
    ]


class ExtendedLimits(ct.Structure):
    _fields_ = [
        ("basic", BasicLimits), ("io_counters", ct.c_ulonglong * 6),
        ("process_memory_limit", ct.c_size_t), ("job_memory_limit", ct.c_size_t),
        ("peak_process_memory", ct.c_size_t), ("peak_job_memory", ct.c_size_t),
    ]


class Accounting(ct.Structure):
    _fields_ = [
        ("times", ct.c_longlong * 4), ("page_faults", w.DWORD),
        ("total", w.DWORD), ("active", w.DWORD), ("total_terminated", w.DWORD),
    ]


class StartInfo(ct.Structure):
    _fields_ = [
        ("size", w.DWORD), ("reserved", w.LPWSTR), ("desktop", w.LPWSTR),
        ("title", w.LPWSTR), ("geometry", w.DWORD * 8),
        ("show_window", w.WORD), ("reserved_size", w.WORD), ("reserved2", ct.c_void_p),
        ("stdin", w.HANDLE), ("stdout", w.HANDLE), ("stderr", w.HANDLE),
        ("attributes", ct.c_void_p),
    ]


class ProcessInfo(ct.Structure):
    _fields_ = [
        ("process", w.HANDLE), ("thread", w.HANDLE),
        ("pid", w.DWORD), ("tid", w.DWORD),
    ]


class PowerStatus(ct.Structure):
    _fields_ = [
        ("ac_line_status", w.BYTE), ("battery_flag", w.BYTE),
        ("battery_life_percent", w.BYTE), ("system_status_flag", w.BYTE),
        ("battery_life_time", w.DWORD), ("battery_full_life_time", w.DWORD),
    ]


kernel32 = ct.WinDLL("kernel32", use_last_error=True)
wevtapi = ct.WinDLL("wevtapi", use_last_error=True)
void = ct.c_void_p
bool_ = w.BOOL
dword = w.DWORD
handle = w.HANDLE
lp_dword = ct.POINTER(dword)
_close = bind(kernel32, "CloseHandle", bool_, handle)
_create_job = bind(kernel32, "CreateJobObjectW", handle, void, w.LPCWSTR)
_set_job = bind(kernel32, "SetInformationJobObject", bool_, handle, ct.c_int, void, dword)
_query_job = bind(kernel32, "QueryInformationJobObject", bool_, handle, ct.c_int, void,
                  dword, lp_dword)
_terminate_job = bind(kernel32, "TerminateJobObject", bool_, handle, w.UINT)
_initialize_attributes = bind(kernel32, "InitializeProcThreadAttributeList", bool_,
                              void, dword, dword, ct.POINTER(ct.c_size_t))
_update_attributes = bind(kernel32, "UpdateProcThreadAttribute", bool_,
                          void, dword, ct.c_size_t, void, ct.c_size_t, void, void)
_delete_attributes = bind(kernel32, "DeleteProcThreadAttributeList", None, void)
_create_process = bind(kernel32, "CreateProcessW", bool_, w.LPCWSTR, w.LPWSTR, void,
                       void, bool_, dword, void, w.LPCWSTR,
                       ct.POINTER(StartInfo), ct.POINTER(ProcessInfo))
_is_in_job = bind(kernel32, "IsProcessInJob", bool_, handle, handle, ct.POINTER(bool_))
_resume = bind(kernel32, "ResumeThread", dword, handle)
_wait = bind(kernel32, "WaitForSingleObject", dword, handle, dword)
_get_exit_code = bind(kernel32, "GetExitCodeProcess", bool_, handle, lp_dword)
_open_process = bind(kernel32, "OpenProcess", handle, dword, bool_, dword)
_get_power = bind(kernel32, "GetSystemPowerStatus", bool_, ct.POINTER(PowerStatus))
_create_mutex = bind(kernel32, "CreateMutexW", handle, void, bool_, w.LPCWSTR)
_create_event = bind(kernel32, "CreateEventW", handle, void, bool_, bool_, w.LPCWSTR)
_evt_subscribe = bind(wevtapi, "EvtSubscribe", handle, handle, handle, w.LPCWSTR,
                      w.LPCWSTR, handle, void, void, dword)
_evt_next = bind(wevtapi, "EvtNext", bool_, handle, dword, ct.POINTER(handle),
                  dword, dword, lp_dword)
_evt_close = bind(wevtapi, "EvtClose", bool_, handle)


CREATE_SUSPENDED = 0x00000004
CREATE_UNICODE_ENVIRONMENT = 0x00000400
EXTENDED_STARTUPINFO_PRESENT = 0x00080000
CREATE_NO_WINDOW = 0x08000000
PROC_THREAD_ATTRIBUTE_JOB_LIST = 0x0002000D
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_BASIC_ACCOUNTING = 1
JOB_EXTENDED_LIMITS = 9
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 258
ERROR_ALREADY_EXISTS = 183
ERROR_NO_MORE_ITEMS = 259
ERROR_TIMEOUT = 1460
EVT_SUBSCRIBE_TO_FUTURE_EVENTS = 1
EVT_SUBSCRIBE_STRICT = 0x10000
SYNCHRONIZE = 0x00100000


def checked(result):
    if not result:
        raise ct.WinError(ct.get_last_error())
    return result


def on_ac():
    status = PowerStatus()
    checked(_get_power(ct.byref(status)))
    return status.ac_line_status == 1


def is_signaled(item, milliseconds=0):
    status = _wait(item, milliseconds)
    if status == WAIT_OBJECT_0:
        return True
    if status == WAIT_TIMEOUT:
        return False
    raise ct.WinError(ct.get_last_error())


def open_process_for_wait(pid):
    return checked(_open_process(SYNCHRONIZE, False, pid))


@contextmanager
def unique_queue():
    lock = checked(_create_mutex(None, False, r"Local\BlackwellAutonomousLabGpuQueue"))
    duplicate = ct.get_last_error() == ERROR_ALREADY_EXISTS
    try:
        if duplicate:
            raise RuntimeError("another watchdog holds the session GPU queue")
        yield
    finally:
        checked(_close(lock))


class ResetEvents:
    """Watch System channel TDR indications and NVIDIA driver warnings/errors."""

    query = (
        "*[System[(Provider[@Name='Display'] and EventID=4101) or "
        "(Provider[@Name='nvlddmkm'] and (Level=1 or Level=2 or Level=3))]]"
    )

    def __enter__(self):
        self.signal = checked(_create_event(None, True, False, None))
        try:
            self.subscription = checked(_evt_subscribe(
                None, self.signal, "System", self.query, None, None, None,
                EVT_SUBSCRIBE_TO_FUTURE_EVENTS | EVT_SUBSCRIBE_STRICT,
            ))
        except BaseException:
            _close(self.signal)
            raise
        return self

    def __exit__(self, *_):
        try:
            checked(_evt_close(self.subscription))
        finally:
            checked(_close(self.signal))

    def check_pending(self):
        # Poll even without a signal, so a broken subscription cannot appear idle.
        item = handle()
        count = dword()
        if _evt_next(self.subscription, 1, ct.byref(item), 0, 0, ct.byref(count)):
            try:
                return True
            finally:
                if item:
                    checked(_evt_close(item))
        error = ct.get_last_error()
        if error in (ERROR_NO_MORE_ITEMS, ERROR_TIMEOUT):
            return False
        raise ct.WinError(error)


class Job:
    def __enter__(self):
        self.job = checked(_create_job(None, None))
        self.info = ProcessInfo()
        limits = ExtendedLimits()
        limits.basic.flags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        try:
            checked(_set_job(self.job, JOB_EXTENDED_LIMITS, ct.byref(limits),
                             ct.sizeof(limits)))
        except BaseException:
            _close(self.job)
            raise
        return self

    def __exit__(self, *_):
        try:
            # Closing the last handle also kills all active descendants.
            checked(_close(self.job))
        finally:
            if self.info.thread:
                _close(self.info.thread)
            if self.info.process:
                _close(self.info.process)

    def start_suspended(self, command, cwd, *, environment=None, job_handle=None):
        # STARTUPINFOEX atomically enrolls the process. There is no interval in
        # which a crash of the watchdog could leave a suspended, unowned process.
        info = StartInfo()
        info.size = ct.sizeof(info)
        required = ct.c_size_t()
        _initialize_attributes(None, 1, 0, ct.byref(required))
        storage = ct.create_string_buffer(required.value)
        info.attributes = ct.cast(storage, void)
        checked(_initialize_attributes(info.attributes, 1, 0, ct.byref(required)))
        handles = (handle * 1)(self.job if job_handle is None else job_handle)
        arguments = ct.create_unicode_buffer(subprocess.list2cmdline(command))
        environment_block = None
        flags = CREATE_SUSPENDED | EXTENDED_STARTUPINFO_PRESENT | CREATE_NO_WINDOW
        if environment is not None:
            entries = sorted(environment.items(), key=lambda item: item[0].upper())
            environment_block = ct.create_unicode_buffer(
                "\0".join(f"{key}={value}" for key, value in entries) + "\0"
            )
            flags |= CREATE_UNICODE_ENVIRONMENT
        try:
            checked(_update_attributes(info.attributes, 0, PROC_THREAD_ATTRIBUTE_JOB_LIST,
                                       handles, ct.sizeof(handles), None, None))
            checked(_create_process(
                command[0], arguments, None, None, False, flags, environment_block,
                str(cwd), ct.byref(info), ct.byref(self.info),
            ))
        finally:
            _delete_attributes(info.attributes)
        enrolled = bool_()
        checked(_is_in_job(self.info.process, self.job, ct.byref(enrolled)))
        if not enrolled.value:
            raise RuntimeError("created process did not enroll in the watchdog job")

    def resume(self):
        if _resume(self.info.thread) != 1:
            raise RuntimeError("could not resume the enrolled process from its initial suspension")

    def exit_code(self):
        if not is_signaled(self.info.process):
            return None
        result = dword()
        checked(_get_exit_code(self.info.process, ct.byref(result)))
        return result.value

    def accounting(self):
        data = Accounting()
        checked(_query_job(self.job, JOB_BASIC_ACCOUNTING, ct.byref(data),
                           ct.sizeof(data), None))
        return data

    def stop(self):
        if self.accounting().active:
            checked(_terminate_job(self.job, 125))
        deadline = time.monotonic() + 2
        while self.accounting().active:
            if time.monotonic() >= deadline:
                raise RuntimeError("active process remains after TerminateJobObject")
            time.sleep(0.01)
        return self.accounting().total
