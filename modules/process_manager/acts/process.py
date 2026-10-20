# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Акты модуля над чужими процессами по ручке «pid + жетон старта» — семейство `sys.process.*` (рядом с актами ядра
`sys.process.list` / `alive` / `start_token`, которые тоже работают по pid, не по талону запуска).

Ядро умеет снимать только процесс, запущенный самим вызывающим (`proc.kill` по талону `proc.spawn`); менеджеру
процессов нужно другое — любой процесс машины по ручке из перечня (арх модуля §10, II.3). Пять актов:

- `sys.process.parent(pid)` — pid родителя или `None`;
- `sys.process.kill(pid, start_token, hard)` — мягкий или жёсткий сигнал; `False` — процесса с этой ручкой уже нет;
- `sys.process.priority(pid, start_token, level)` — именованный уровень приоритета;
- `sys.process.affinity(pid, start_token, cores)` — привязка к ядрам процессора;
- `sys.process.command_line(pid, start_token)` — командная строка кортежем строк или `None`.

Все — атомарные синхронные: один системный вызов (или чтение `/proc` из памяти ядра ОС), как `sys.process.alive`
ядра; атомарность нужна утверждению «процесс из нашего дерева», которое синхронно (арх §11) и поднимается по
родителям. Жетон старта — тот же, что у акта ядра `sys.process.start_token` (`sync/processes.py`, один источник).

**Ручка проверяется до действия.** Где ОС умеет закрепить процесс за дескриптором (Linux — `pidfd`, Windows — хендл
процесса), проверка жетона и действие идут через один дескриптор: переиспользованный pid не подменит процесс между
ними. Где не умеет (macOS, приоритет и привязка на POSIX), окно между проверкой и действием — один системный вызов.

Ошибки: ответ ОС («нет прав», «не поддерживается на платформе») — `OSError` вызывающему; неверный уровень или номер
ядра — `ActRefusedValueError` (отказ по смыслу аргумента)."""
import errno
import os
import signal
import sys

from kernel.acts.errors import ActRefusedValueError
from kernel.acts.model import KIND_ATOMIC, PUBLIC, SYNC, ActArgument
from sync.processes import process_inspector

PARENT_ACT = 'sys.process.parent'
KILL_ACT = 'sys.process.kill'
PRIORITY_ACT = 'sys.process.priority'
AFFINITY_ACT = 'sys.process.affinity'
COMMAND_LINE_ACT = 'sys.process.command_line'

CATEGORIES = ('process', 'system', 'local')
KILL_CATEGORIES = ('process', 'irreversible', 'system', 'local')

#: Именованные уровни приоритета → (nice POSIX, класс приоритета Windows). Реального времени нет: такой уровень
#: способен остановить машину, и выдавать его агенту не следует ни при каких правах.
PRIORITY_LEVELS = {
    'idle': (19, 0x00000040),
    'below_normal': (10, 0x00004000),
    'normal': (0, 0x00000020),
    'above_normal': (-5, 0x00008000),
    'high': (-10, 0x00000080),
}

_WINDOWS = sys.platform == 'win32'
_LINUX = sys.platform.startswith('linux')
# Права хендла Windows: завершение, смена приоритета и привязки, чтение сведений.
_PROCESS_TERMINATE = 0x0001
_PROCESS_SET_INFORMATION = 0x0200
_PROCESS_QUERY_LIMITED = 0x1000
_ERROR_INVALID_PARAMETER = 87
_TH32CS_SNAPPROCESS = 0x00000002
_MAX_PATH = 260
#: Сообщение окну «закрыться» — то же, что крестик в заголовке.
_WM_CLOSE = 0x0010


def _check_pid(act, pid):
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        raise ActRefusedValueError(f'{act}: pid — целое больше нуля, получено {pid!r}')


def _check_token(act, token):
    if not isinstance(token, int) or isinstance(token, bool):
        raise ActRefusedValueError(f'{act}: жетон старта — целое, получено {token!r}')


def _unsupported(act, what):
    return OSError(errno.ENOTSUP, f'{act}: {what} на этой платформе ({sys.platform}) не поддерживается')


# --- Windows: хендл процесса закрепляет его личность ------------------------------------------------------------

def _win_open(pid, access):
    """`(kernel32, хендл)`; процесса нет — `(kernel32, None)`; нет доступа — `PermissionError`."""
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    handle = kernel32.OpenProcess(access | _PROCESS_QUERY_LIMITED, False, pid)
    if handle:
        return kernel32, handle
    code = ctypes.get_last_error()
    if code == _ERROR_INVALID_PARAMETER:
        return kernel32, None
    raise ctypes.WinError(code)


def _win_creation(kernel32, handle):
    import ctypes
    times = [ctypes.c_ulonglong() for _ in range(4)]
    if not kernel32.GetProcessTimes(handle, *(ctypes.byref(item) for item in times)):
        raise ctypes.WinError(ctypes.get_last_error())
    return times[0].value


def _win_act(pid, token, access, action):
    """Открыть процесс, сверить жетон на том же хендле, выполнить `action(kernel32, handle)`; `False` — процесса с
    этой ручкой нет."""
    import ctypes
    kernel32, handle = _win_open(pid, access)
    if handle is None:
        return False
    try:
        if _win_creation(kernel32, handle) != token:
            return False
        if not action(kernel32, handle):
            raise ctypes.WinError(ctypes.get_last_error())
        return True
    finally:
        kernel32.CloseHandle(handle)


def _win_close_windows(pid):
    """Мягкое снятие на Windows: `WM_CLOSE` каждому окну верхнего уровня процесса — так закрывается программа по
    крестику, она успевает спросить «сохранить?» и прибрать за собой. Номер не переиспользуется, пока открыт хендл
    процесса, поэтому окна берутся по номеру, а хендл держит личность. Окон нет — мягкого варианта нет: ENOTSUP."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    windows = []
    owner = wintypes.DWORD()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def collect(hwnd, _parameter):
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid:
            windows.append(hwnd)
        return True

    user32.EnumWindows(collect, 0)
    if not windows:
        raise _unsupported(KILL_ACT, 'мягкое снятие процесса без окон')
    for hwnd in windows:
        user32.PostMessageW(hwnd, _WM_CLOSE, 0, 0)
    return True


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


# --- POSIX ---------------------------------------------------------------------------------------------------------

def _linux_parent(pid):
    try:
        with open(f'/proc/{pid}/stat', 'rb') as handle:
            stat = handle.read()
    except (FileNotFoundError, ProcessLookupError):
        return None
    fields = stat.rpartition(b')')[2].split()
    parent = int(fields[1]) if len(fields) > 1 else 0          # поле 4 `ppid` — индекс 1 после состояния
    return parent or None


def _posix_matches(pid, token):
    return process_inspector().start_token(pid) == token


def _linux_kill(pid, token, signum):
    """Через `pidfd`: дескриптор закрепляет процесс, жетон сверяется после открытия — сигнал уйдёт именно ему."""
    try:
        descriptor = os.pidfd_open(pid)
    except ProcessLookupError:
        return False
    except OSError as error:
        if error.errno != errno.ENOSYS:
            raise
        return _posix_kill(pid, token, signum)          # ядро Linux старше 5.3: pidfd нет — проверка, затем kill
    try:
        if not _posix_matches(pid, token):
            return False
        try:
            signal.pidfd_send_signal(descriptor, signum)
        except ProcessLookupError:
            return False
        return True
    finally:
        os.close(descriptor)


def _posix_kill(pid, token, signum):
    if not _posix_matches(pid, token):
        return False
    try:
        os.kill(pid, signum)
    except ProcessLookupError:
        return False
    return True


# --- тела актов ----------------------------------------------------------------------------------------------------

def process_parent(pid):
    """pid родителя процесса `pid` или `None`: процесса нет, родителя нет (корень) или ОС его не отдаёт."""
    _check_pid(PARENT_ACT, pid)
    if _LINUX:
        return _linux_parent(pid)
    if _WINDOWS:
        return _win_parent(pid)
    for item_pid, _name, _start, parent, _path in process_inspector().list_processes(want_parent=True):
        if item_pid == pid:
            return parent or None
    return None


def process_kill(pid, start_token, hard):
    """Сигнал завершения процессу с ручкой `(pid, start_token)`: мягкий (`hard=False` — просьба завершиться, процесс
    успевает прибрать за собой) или жёсткий. `True` — сигнал доставлен; `False` — процесса с этой ручкой уже нет.
    Мягкое на Windows — `WM_CLOSE` окнам процесса (решение архитектора 20.10); процесс без окон мягкого варианта не
    имеет — `OSError` (ENOTSUP), вызывающий решает сам."""
    _check_pid(KILL_ACT, pid)
    _check_token(KILL_ACT, start_token)
    if not isinstance(hard, bool):
        raise ActRefusedValueError(f'{KILL_ACT}: hard — булево, получено {hard!r}')
    if _WINDOWS:
        if not hard:
            return _win_act(pid, start_token, 0, lambda kernel32, handle: _win_close_windows(pid))
        return _win_act(pid, start_token, _PROCESS_TERMINATE, lambda kernel32, handle: kernel32.TerminateProcess(handle, 1))
    signum = signal.SIGKILL if hard else signal.SIGTERM
    if _LINUX and hasattr(os, 'pidfd_open'):
        return _linux_kill(pid, start_token, signum)
    return _posix_kill(pid, start_token, signum)


def process_priority(pid, start_token, level):
    """Именованный уровень приоритета (`PRIORITY_LEVELS`) процессу с ручкой; `False` — процесса уже нет. Повышение
    выше обычного ОС обычно разрешает только администратору — `PermissionError`."""
    _check_pid(PRIORITY_ACT, pid)
    _check_token(PRIORITY_ACT, start_token)
    if level not in PRIORITY_LEVELS:
        raise ActRefusedValueError(f'{PRIORITY_ACT}: уровня {level!r} нет; допустимы {tuple(PRIORITY_LEVELS)}')
    nice, priority_class = PRIORITY_LEVELS[level]
    if _WINDOWS:
        return _win_act(pid, start_token, _PROCESS_SET_INFORMATION,
                        lambda kernel32, handle: kernel32.SetPriorityClass(handle, priority_class))
    if not hasattr(os, 'setpriority'):
        raise _unsupported(PRIORITY_ACT, 'приоритет процесса')
    if not _posix_matches(pid, start_token):
        return False
    try:
        os.setpriority(os.PRIO_PROCESS, pid, nice)
    except ProcessLookupError:
        return False
    return True


def process_affinity(pid, start_token, cores):
    """Привязка процесса с ручкой к ядрам `cores` (номера с нуля); `False` — процесса уже нет. macOS привязки не
    знает — `OSError` (ENOTSUP)."""
    _check_pid(AFFINITY_ACT, pid)
    _check_token(AFFINITY_ACT, start_token)
    total = os.cpu_count() or 1
    if (not isinstance(cores, (tuple, list)) or not cores
            or any(not isinstance(core, int) or isinstance(core, bool) or not 0 <= core < total for core in cores)):
        raise ActRefusedValueError(f'{AFFINITY_ACT}: ядра — непустой перечень номеров от 0 до {total - 1}, '
                                   f'получено {cores!r}')
    if _WINDOWS:
        if max(cores) >= 64:
            raise _unsupported(AFFINITY_ACT, 'привязка к ядрам с номером 64 и выше')
        mask = sum(1 << core for core in set(cores))
        return _win_act(pid, start_token, _PROCESS_SET_INFORMATION,
                        lambda kernel32, handle: kernel32.SetProcessAffinityMask(handle, mask))
    if not hasattr(os, 'sched_setaffinity'):
        raise _unsupported(AFFINITY_ACT, 'привязка процесса к ядрам')
    if not _posix_matches(pid, start_token):
        return False
    try:
        os.sched_setaffinity(pid, set(cores))
    except ProcessLookupError:
        return False
    return True


def process_command_line(pid, start_token):
    """Командная строка процесса с ручкой кортежем строк; `None` — процесса нет, строка недоступна (ядерный поток,
    нет прав) или платформа её не отдаёт (сейчас её отдаёт только Linux)."""
    _check_pid(COMMAND_LINE_ACT, pid)
    _check_token(COMMAND_LINE_ACT, start_token)
    if not _LINUX:
        return None
    try:
        with open(f'/proc/{pid}/cmdline', 'rb') as handle:
            raw = handle.read()
    except (FileNotFoundError, ProcessLookupError, PermissionError):
        return None
    if not raw or not _posix_matches(pid, start_token):
        return None
    return tuple(part.decode('utf-8', 'replace') for part in raw.rstrip(b'\0').split(b'\0'))


PID = ActArgument('pid', kind='int', description='номер процесса')
TOKEN = ActArgument('start_token', kind='int', description='жетон старта процесса (sys.process.start_token)')

#: Паспорта актов: (имя, тело, категории, аргументы, описание) — регистрирует `main.init`.
ACTS = (
    (PARENT_ACT, process_parent, CATEGORIES, (PID,), 'pid родителя процесса или None'),
    (KILL_ACT, process_kill, KILL_CATEGORIES,
     (PID, TOKEN, ActArgument('hard', kind='bool', description='жёстко (true) или мягко (false)')),
     'снять процесс по ручке «pid + жетон старта»: мягкий или жёсткий сигнал; False — процесса уже нет'),
    (PRIORITY_ACT, process_priority, CATEGORIES,
     (PID, TOKEN, ActArgument('level', kind='str', description='уровень: ' + ', '.join(PRIORITY_LEVELS))),
     'выставить именованный уровень приоритета процессу по ручке; False — процесса уже нет'),
    (AFFINITY_ACT, process_affinity, CATEGORIES,
     (PID, TOKEN, ActArgument('cores', kind='tuple', description='номера ядер процессора с нуля')),
     'привязать процесс по ручке к ядрам процессора; False — процесса уже нет'),
    (COMMAND_LINE_ACT, process_command_line, CATEGORIES, (PID, TOKEN),
     'командная строка процесса по ручке кортежем строк или None'),
)
KIND = KIND_ATOMIC
SYNCHRONY = SYNC
VISIBILITY = PUBLIC
