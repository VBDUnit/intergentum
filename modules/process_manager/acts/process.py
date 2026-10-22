# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Акт модуля `sys.process.parent(pid)` — pid родителя процесса или `None` (рядом с актами ядра `sys.process.alive` /
`start_token`, которые тоже работают по pid).

Снятие, приоритет и привязку к ядрам модуль делает актами ядра по ручке «pid + жетон старта» (`proc.terminate`,
`proc.priority`, `proc.affinity`), командную строку берёт полем `command_line` перечня `sys.process.list`. Своим
остался только родитель: утверждение «процесс из нашего дерева» синхронное (арх §11) и поднимается по родителям, а
из синхронной проверки можно звать только атомарный акт. У ядра родитель есть лишь полем перечня всей машины — акт
голый и для подъёма по одному процессу слишком тяжёлый.

Атомарный синхронный: один системный вызов (или чтение `/proc` из памяти ядра ОС), как `sys.process.alive` ядра.
Ошибки: ответ ОС — `OSError` вызывающему; неверный pid — `ActRefusedValueError` (отказ по смыслу аргумента)."""
import sys

from kernel.acts.errors import ActRefusedValueError
from kernel.acts.model import KIND_ATOMIC, PUBLIC, SYNC, ActArgument
from sync.processes import process_inspector

PARENT_ACT = 'sys.process.parent'

CATEGORIES = ('process', 'system', 'local')

_WINDOWS = sys.platform == 'win32'
_LINUX = sys.platform.startswith('linux')
_TH32CS_SNAPPROCESS = 0x00000002
_MAX_PATH = 260


def _check_pid(act, pid):
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        raise ActRefusedValueError(f'{act}: pid must be an integer greater than zero, got {pid!r}')


def _win_parent(pid):
    import ctypes
    from ctypes import wintypes

    class ProcessEntry(ctypes.Structure):
        _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD), ('th32ProcessID', wintypes.DWORD),
                    ('th32DefaultHeapID', ctypes.POINTER(ctypes.c_ulong)), ('th32ModuleID', wintypes.DWORD),
                    ('cntThreads', wintypes.DWORD), ('th32ParentProcessID', wintypes.DWORD),
                    ('pcPriClassBase', ctypes.c_long), ('dwFlags', wintypes.DWORD),
                    ('szExeFile', ctypes.c_wchar * _MAX_PATH)]

    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snapshot = kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        entry = ProcessEntry()
        entry.dwSize = ctypes.sizeof(ProcessEntry)
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            if entry.th32ProcessID == pid:
                return int(entry.th32ParentProcessID) or None
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        return None
    finally:
        kernel32.CloseHandle(snapshot)


def _linux_parent(pid):
    try:
        with open(f'/proc/{pid}/stat', 'rb') as handle:
            stat = handle.read()
    except (FileNotFoundError, ProcessLookupError):
        return None
    fields = stat.rpartition(b')')[2].split()
    parent = int(fields[1]) if len(fields) > 1 else 0          # поле 4 `ppid` — индекс 1 после состояния
    return parent or None


def process_parent(pid):
    """pid родителя процесса `pid` или `None`: процесса нет, родителя нет (корень) или ОС его не отдаёт."""
    _check_pid(PARENT_ACT, pid)
    if _LINUX:
        return _linux_parent(pid)
    if _WINDOWS:
        return _win_parent(pid)
    for item_pid, _name, _start, parent, _path, _command in process_inspector().list_processes(want_parent=True):
        if item_pid == pid:
            return parent or None
    return None


PID = ActArgument('pid', kind='int', description='номер процесса')

#: Паспорта актов: (имя, тело, категории, аргументы, описание) — регистрирует `main.init`.
ACTS = (
    (PARENT_ACT, process_parent, CATEGORIES, (PID,), 'pid родителя процесса или None'),
)
KIND = KIND_ATOMIC
SYNCHRONY = SYNC
VISIBILITY = PUBLIC
