# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment

"""Потолок памяти на процесс-исполнитель — бэкстоп ПОВЕРХ серотонина (на случай дыры в его учёте).

Всё ставится В ДОЧЕРНЕМ воркере, в самом начале его жизни (install_in_worker), ДО приёма задач.
Чужой код этого не достанет: он исполняется нашим интерпретатором и не имеет доступа ни к потокам
Python, ни к resource/ctypes, ни к os._exit. Подделать getrusage он тоже не может (это ядро).

Матрица (всё stdlib):
  Linux   — RLIMIT_AS (жёсткая стена ядра по виртуальному адресному пространству) + мягкий монитор;
  macOS   — только мягкий монитор (RLIMIT_AS на маке не работает — известный факт);
  Windows — только Job Object (жёсткая стена по commit); мягкого нет (модуля resource на винде нет).

Единицы getrusage.ru_maxrss разные: Linux/BSD — КИЛОБАЙТЫ, macOS — БАЙТЫ. Нормализуем по платформе.
Кап задаётся в МЕГАБАЙТАХ (config). Жёсткая стена = кап + надбавка (config), т.к. меряет другое
(VA/commit, а не RSS) и без запаса ложно убивала бы нормальный воркер.
"""

import os
import sys
import time
import threading

from .. import config

_job_handle = None          # Windows: держим дескриптор job живым (закрытие снимет лимит)
_monitor_thread = None      # Unix: ссылка на поток-монитор


# ───────── измерение памяти (Unix) ─────────

def rss_mb():
    """Пик RSS текущего процесса в МБ через getrusage. Linux: ru_maxrss в КБ; macOS: в байтах."""
    import resource
    raw = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if sys.platform == "darwin":
        return raw / (1024.0 * 1024.0)        # байты -> МБ
    return raw / 1024.0                        # КБ -> МБ (Linux/BSD)


def over_cap(rss_value_mb, cap_mb):
    """Предикат превышения (выделен ради тестируемости логики порога)."""
    return rss_value_mb > cap_mb


# ───────── мягкий монитор (Linux + macOS) ─────────

def start_soft_monitor(cap_mb, interval_sec):
    """Фоновый поток-сторож: пик RSS > cap_mb -> процесс гасит сам себя (хозяин увидит WORKER_CRASHED).

    Монитор ОБЯЗАН жить: любой внутренний сбой не должен его убить (широкий except), иначе мягкая
    защита молча исчезнет. Поток демонический — не мешает завершению воркера.
    """
    def loop():
        while True:
            try:
                time.sleep(interval_sec)
                if over_cap(rss_mb(), cap_mb):
                    os._exit(137)                  # 128+9: «убит по памяти», как от внешнего KILL
            except Exception:
                try:
                    time.sleep(interval_sec)       # не сдаёмся: переждём и продолжим
                except Exception:
                    pass
    global _monitor_thread
    _monitor_thread = threading.Thread(target=loop, name="typhon_heavy-mem-monitor", daemon=True)
    _monitor_thread.start()
    return _monitor_thread


# ───────── жёсткая стена ядра ─────────

def apply_hard_cap_linux(hard_mb):
    """Linux: RLIMIT_AS (виртуальное адресное пространство). Превышение -> аллокации падают MemoryError /
    процесс убивается ядром. Не повышаем существующий жёсткий предел, если он уже ниже нашего."""
    import resource
    want = hard_mb * 1024 * 1024
    _, hard = resource.getrlimit(resource.RLIMIT_AS)
    if hard != resource.RLIM_INFINITY:
        want = min(want, hard)
    resource.setrlimit(resource.RLIMIT_AS, (want, hard))


def apply_hard_cap_windows(hard_mb):
    """Windows: посадить СЕБЯ в Job Object с лимитом памяти на процесс (commit). На Win8+ допускается
    вложенный job, так что даже если воркер уже в чьём-то job — создастся вложенный. Дескриптор job
    держим в модуле живым: его закрытие сняло бы лимит. Это ручная ctypes-обвязка Win32 API."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    # JOBOBJECT_BASIC_LIMIT_INFORMATION + IO_COUNTERS + EXTENDED (нужен ProcessMemoryLimit)
    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", wintypes.LARGE_INTEGER),
            ("PerJobUserTimeLimit", wintypes.LARGE_INTEGER),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.POINTER(wintypes.ULONG)),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [("ReadOperationCount", ctypes.c_ulonglong),
                    ("WriteOperationCount", ctypes.c_ulonglong),
                    ("OtherOperationCount", ctypes.c_ulonglong),
                    ("ReadTransferCount", ctypes.c_ulonglong),
                    ("WriteTransferCount", ctypes.c_ulonglong),
                    ("OtherTransferCount", ctypes.c_ulonglong)]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
    JobObjectExtendedLimitInformation = 9

    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())

    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_PROCESS_MEMORY
    info.ProcessMemoryLimit = hard_mb * 1024 * 1024
    ok = kernel32.SetInformationJobObject(
        job, JobObjectExtendedLimitInformation, ctypes.byref(info), ctypes.sizeof(info))
    if not ok:
        kernel32.CloseHandle(job)
        raise ctypes.WinError(ctypes.get_last_error())

    cur = kernel32.GetCurrentProcess()
    if not kernel32.AssignProcessToJobObject(job, cur):
        kernel32.CloseHandle(job)
        raise ctypes.WinError(ctypes.get_last_error())

    global _job_handle
    _job_handle = job          # держим живым на всё время жизни процесса


# ───────── единая установка в воркере ─────────

def install_in_worker():
    """Поставить потолок памяти. Зовётся в старте дочернего воркера ДО приёма задач.

    Любой сбой установки НЕ валит воркер (лучше воркер без жёсткой стены, чем без воркера) — на
    Linux/Win останется хотя бы что-то, на маке мягкий монитор. Если кап выключен — ничего не делаем.
    """
    cap = config.memory_cap_mb()
    if not cap:
        return
    hard = config.memory_hard_cap_mb()
    interval = config.memory_check_interval_sec(sys.platform)

    if sys.platform.startswith("linux"):
        try:
            apply_hard_cap_linux(hard)            # жёсткая стена
        except Exception:
            pass
        start_soft_monitor(cap, interval)          # + мягкий монитор
    elif sys.platform == "darwin":
        start_soft_monitor(cap, interval)          # только мягкий (жёсткой на маке нет)
    elif sys.platform == "win32":
        try:
            apply_hard_cap_windows(hard)           # только жёсткая (мягкого нет — нет resource)
        except Exception:
            pass
