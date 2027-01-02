"""
Holds a program and all it starts, also what has lost its parent. taskkill follows only living parents, and a shell of
Git for Windows ends the process in between when it starts a program.
What the program starts before it is in the job, in its first milliseconds, can stay outside.
"""

import ctypes
import logging
import subprocess
import sys

# JobObjectExtendedLimitInformation and JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE of winnt.h
_EXTENDED_LIMITS = 9
_KILL_WHEN_CLOSED = 0x2000


class _BasicLimits(ctypes.Structure):
    _fields_ = (
        ('PerProcessUserTimeLimit', ctypes.c_int64),
        ('PerJobUserTimeLimit', ctypes.c_int64),
        ('LimitFlags', ctypes.c_uint32),
        ('MinimumWorkingSetSize', ctypes.c_size_t),
        ('MaximumWorkingSetSize', ctypes.c_size_t),
        ('ActiveProcessLimit', ctypes.c_uint32),
        ('Affinity', ctypes.c_size_t),
        ('PriorityClass', ctypes.c_uint32),
        ('SchedulingClass', ctypes.c_uint32),
    )


class _ExtendedLimits(ctypes.Structure):
    _fields_ = (
        ('BasicLimitInformation', _BasicLimits),
        ('IoInfo', ctypes.c_uint64 * 6),
        ('ProcessMemoryLimit', ctypes.c_size_t),
        ('JobMemoryLimit', ctypes.c_size_t),
        ('PeakProcessMemoryUsed', ctypes.c_size_t),
        ('PeakJobMemoryUsed', ctypes.c_size_t),
    )


class WindowsJob:
    def __init__(self, process: subprocess.Popen) -> None:
        "Without a job, for example because Windows refuses it, the program runs all the same."
        self._handle: int | None = None
        if sys.platform != 'win32':
            return
        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        # Without the types, a handle is cut to 32 bits.
        kernel32.CreateJobObjectW.restype = ctypes.c_void_p
        kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, ctypes.c_wchar_p)
        kernel32.SetInformationJobObject.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32)
        kernel32.AssignProcessToJobObject.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
        kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
        self._kernel32 = kernel32
        handle = kernel32.CreateJobObjectW(None, None)
        if not handle:
            self._log_refusal()
            return
        limits = _ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = _KILL_WHEN_CLOSED
        is_ready = kernel32.SetInformationJobObject(
            handle, _EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)
        ) and kernel32.AssignProcessToJobObject(handle, int(process._handle))
        if is_ready:
            self._handle = handle
        else:
            self._log_refusal()
            kernel32.CloseHandle(handle)

    def _log_refusal(self) -> None:
        logging.debug('Windows gives no job for the program: error %d', ctypes.get_last_error())

    def end(self) -> None:
        "Windows ends all processes of the job with its last handle. It also closes that one if Moodle-DL crashes."
        if self._handle is not None:
            self._kernel32.CloseHandle(self._handle)
            self._handle = None
