# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Собственная группа proc.spawn на Windows. Лидер начинает исполняться уже внутри Job Object."""
import ctypes
from ctypes import wintypes
import subprocess


CREATE_SUSPENDED = 0x00000004
TH32CS_SNAPTHREAD = 0x00000004
THREAD_SUSPEND_RESUME = 0x0002
ERROR_NO_MORE_FILES = 18
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class ThreadEntry(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('usage', wintypes.DWORD), ('tid', wintypes.DWORD),
                ('pid', wintypes.DWORD), ('base_priority', wintypes.LONG),
                ('delta_priority', wintypes.LONG), ('flags', wintypes.DWORD)]


_kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)


def _function(name, result, *arguments):
    func = getattr(_kernel32, name)
    func.restype = result
    func.argtypes = arguments
    return func


_create_job = _function('CreateJobObjectW', wintypes.HANDLE, wintypes.LPVOID, wintypes.LPCWSTR)
_assign = _function('AssignProcessToJobObject', wintypes.BOOL, wintypes.HANDLE, wintypes.HANDLE)
_terminate = _function('TerminateJobObject', wintypes.BOOL, wintypes.HANDLE, wintypes.UINT)
_snapshot = _function('CreateToolhelp32Snapshot', wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD)
_first = _function('Thread32First', wintypes.BOOL, wintypes.HANDLE, ctypes.POINTER(ThreadEntry))
_next = _function('Thread32Next', wintypes.BOOL, wintypes.HANDLE, ctypes.POINTER(ThreadEntry))
_open_thread = _function('OpenThread', wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
_resume = _function('ResumeThread', wintypes.DWORD, wintypes.HANDLE)


def _resume_primary(pid):
    # Popen закрыл дескриптор первичного потока. До первого ResumeThread код ребёнка ещё не работал.
    snapshot = _snapshot(TH32CS_SNAPTHREAD, 0)
    if snapshot == INVALID_HANDLE_VALUE:
        raise ctypes.WinError(ctypes.get_last_error())
    snapshot = subprocess.Handle(snapshot)
    try:
        entry = ThreadEntry()
        entry.size = ctypes.sizeof(entry)
        found = _first(snapshot, ctypes.byref(entry))
        while found:
            if entry.pid == pid:
                handle = _open_thread(THREAD_SUSPEND_RESUME, False, entry.tid)
                if not handle:
                    raise ctypes.WinError(ctypes.get_last_error())
                thread = subprocess.Handle(handle)
                try:
                    if _resume(thread) == 0xffffffff:
                        raise ctypes.WinError(ctypes.get_last_error())
                finally:
                    thread.Close()
                return
            entry.size = ctypes.sizeof(entry)
            found = _next(snapshot, ctypes.byref(entry))
        error = ctypes.get_last_error()
        if error != ERROR_NO_MORE_FILES:
            raise ctypes.WinError(error)
        raise ProcessLookupError(f'proc.spawn: не найден первичный поток приостановленного процесса {pid}')
    finally:
        snapshot.Close()


def spawn(argv, **options):
    handle = _create_job(None, None)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    # Как и Popen._handle, этот дескриптор живёт, пока операция держит объект процесса.
    job = subprocess.Handle(handle)
    try:
        process = subprocess.Popen(argv, creationflags=CREATE_SUSPENDED, **options)
        try:
            if not _assign(job, process._handle):
                raise ctypes.WinError(ctypes.get_last_error())
            process.windows_job = job
            _resume_primary(process.pid)
        except BaseException:
            process.kill()
            process.wait()
            for pipe in (process.stdin, process.stdout, process.stderr):
                pipe.close()
            raise
        return process
    except BaseException:
        job.Close()
        raise


def terminate(job):
    if not _terminate(job, 1):
        raise ctypes.WinError(ctypes.get_last_error())
