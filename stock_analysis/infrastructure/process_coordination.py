"""OS locks and Windows lifetime containment for short-lived application workers."""

import os
from contextlib import contextmanager
from pathlib import Path
from time import monotonic, sleep


if os.name == 'nt':
    import ctypes
    import msvcrt
    from ctypes import wintypes as win

    _api = ctypes.WinDLL('kernel32', use_last_error=True)

    class _Overlapped(ctypes.Structure):
        _fields_ = [('internal', ctypes.c_size_t), ('internal_high', ctypes.c_size_t),
                    ('offset', win.DWORD), ('offset_high', win.DWORD), ('event', win.HANDLE)]

    class _BasicJobLimits(ctypes.Structure):
        _fields_ = [('process_time', ctypes.c_longlong), ('job_time', ctypes.c_longlong),
                    ('flags', win.DWORD), ('minimum', ctypes.c_size_t), ('maximum', ctypes.c_size_t),
                    ('active', win.DWORD), ('affinity', ctypes.c_size_t),
                    ('priority', win.DWORD), ('scheduling', win.DWORD)]

    class _JobLimits(ctypes.Structure):
        _fields_ = [('basic', _BasicJobLimits), ('io', ctypes.c_ulonglong * 6),
                    ('process_memory', ctypes.c_size_t), ('job_memory', ctypes.c_size_t),
                    ('peak_process', ctypes.c_size_t), ('peak_job', ctypes.c_size_t)]

    _api.LockFileEx.argtypes = [win.HANDLE, win.DWORD, win.DWORD, win.DWORD, win.DWORD,
                               ctypes.POINTER(_Overlapped)]
    _api.CreateJobObjectW.argtypes = [ctypes.c_void_p, win.LPCWSTR]
    _api.CreateJobObjectW.restype = win.HANDLE
    _api.SetInformationJobObject.argtypes = [win.HANDLE, ctypes.c_int, ctypes.c_void_p, win.DWORD]
    _api.AssignProcessToJobObject.argtypes = [win.HANDLE, win.HANDLE]
    _api.OpenProcess.argtypes = [win.DWORD, win.BOOL, win.DWORD]
    _api.OpenProcess.restype = win.HANDLE
    _api.CloseHandle.argtypes = [win.HANDLE]

    def _try_lock(handle, shared):
        flags = 1 if shared else 3  # Fail immediately, with exclusive access when requested.
        if _api.LockFileEx(msvcrt.get_osfhandle(handle.fileno()), flags, 0, 1, 0, ctypes.byref(_Overlapped())):
            return True
        error = ctypes.get_last_error()
        if error != 33:  # ERROR_LOCK_VIOLATION
            raise ctypes.WinError(error)
        return False
else:
    import fcntl

    def _try_lock(handle, shared):
        try:
            fcntl.flock(handle, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True


@contextmanager
def process_lock(database_path, name, *, shared=False, timeout=60, check_cancelled=None):
    lock_path = Path(str(Path(database_path).resolve()) + '.' + name + '.lock')
    deadline = monotonic() + timeout
    with lock_path.open('a+b') as handle:
        while not _try_lock(handle, shared):
            if check_cancelled:
                check_cancelled()
            if monotonic() >= deadline:
                raise TimeoutError(f'等待进程锁超时：{name}')
            sleep(.05)
        if check_cancelled:
            check_cancelled()
        yield


@contextmanager
def child_lifetime():
    """Return an attach function. Windows releases the child tree when its owner dies."""
    if os.name != 'nt':
        yield lambda pid: None  # The worker watches the parent pipe on these platforms.
        return
    job = _api.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        limits = _JobLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not _api.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())

        def attach(pid):
            process = _api.OpenProcess(0x0101, False, pid)  # SET_QUOTA | TERMINATE
            if not process:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                if not _api.AssignProcessToJobObject(job, process):
                    raise ctypes.WinError(ctypes.get_last_error())
            finally:
                _api.CloseHandle(process)

        yield attach
    finally:
        _api.CloseHandle(job)
