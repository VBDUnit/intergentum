# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сведения о процессах ОС — платформенные ответы на два вопроса мира: жив ли процесс и его «жетон старта».

(арх 006 «Межпроцессный этаж»; вердикт архитектора по вопросу 9 отчёта 1.8.) Одного pid мало: ОС переиспользует
номера, и новый процесс с тем же pid выглядел бы «живым держателем». Жетон старта — момент рождения процесса в
единицах ОС: у переиспользованного pid он другой. Логика личности поверх этих двух ответов (`identity`, `current`,
`is_same`) — одна на всех, в `sync/world.py::World`; сюда она не дублируется.

Устройство: абстрактная база `ProcessInspector` → `PosixProcessInspector` (общее для Unix: `kill(pid, 0)`) →
`LinuxProcessInspector` (`/proc/<pid>/stat`), `MacProcessInspector` (`sysctl KERN_PROC_PID`); отдельно
`WindowsProcessInspector` (`OpenProcess` + `GetProcessTimes`). Фабрика `process_inspector()` смотрит на ОС и отдаёт
один экземпляр на процесс; пользователю всё равно, какая ОС. Расширять — методами базы с реализацией в наследниках
(так сюда лягут, например, ресурсы процесса).

Третий вопрос (заход 1.15б, факты снимка «процессы машины»): `list_processes(want_parent, want_path)` — перечень
процессов машины кортежами `(pid, имя, жетон старта, pid родителя | None, путь исполняемого файла | None)`; родитель
и путь собираются только по запросу (на Linux это лишние чтения `/proc` на каждый процесс). Недоступное на платформе
— `None`, не ошибка; «просто POSIX» перечня не имеет и отдаёт пустой кортеж.

Четвёртый вопрос (письмо №4 пачки A, ТЗ `TZ_kernel_proc_control`): управление процессом по ручке «pid + жетон
старта» — `terminate`, `set_priority`, `set_affinity`, и командная строка `command_line`. Устаревшая ручка (жетон не
совпал или процесса нет) — `False`, не действие над чужим процессом. На POSIX между сверкой жетона и сигналом остаётся
окно в микросекунды (закрыть его можно только `pidfd` с сигналом через модуль `signal`, который ядру запрещён); на
Windows сверка и действие идут по одной ручке ОС. Платформа не умеет — `ProcessControlUnsupportedError`.

Платформенные ветки и `ctypes` — норма слоя (арх 006). Прямые вызовы ОС здесь легальны: этот модуль вместе с
`sync/os_world.py` — белый список мира слоя (линтер `sync_world_outside_provider`); остальной слой спрашивает
`World`.
"""
import os
import struct
import sys
import threading


class ProcessListError(OSError):
    """Перечень процессов на этой платформе не получен или неправдоподобен (ТЗ 1.15ж, пакет 3.4: старые-20): ошибка,
    а не молча пустой кортеж — пустой перечень на платформе, где он обязан быть, неотличим от «процессов нет»."""


class ProcessControlUnsupportedError(OSError):
    """Платформа не умеет этого действия над процессом (привязка к ядрам на macOS, мягкое снятие на Windows)."""


#: Именованные уровни приоритета — одни на все ОС (письмо №4, ТЗ `TZ_kernel_proc_control`); единственное объявление,
#: ядро переиздаёт его в `kernel/acts/results.py`.
PRIORITY_IDLE = 'idle'
PRIORITY_BELOW_NORMAL = 'below_normal'
PRIORITY_NORMAL = 'normal'
PRIORITY_ABOVE_NORMAL = 'above_normal'
PRIORITY_HIGH = 'high'
PRIORITY_LEVELS = (PRIORITY_IDLE, PRIORITY_BELOW_NORMAL, PRIORITY_NORMAL, PRIORITY_ABOVE_NORMAL, PRIORITY_HIGH)
#: POSIX: уровень → `nice` (−20…19; ниже — приоритетнее). Повышать (`nice` < текущего) ОС разрешает только с правами.
POSIX_NICE = {PRIORITY_IDLE: 19, PRIORITY_BELOW_NORMAL: 10, PRIORITY_NORMAL: 0, PRIORITY_ABOVE_NORMAL: -5,
              PRIORITY_HIGH: -10}
#: Номера сигналов POSIX (стандарт фиксирует 15 и 9); модуль `signal` слой не импортирует.
POSIX_SIGTERM = 15
POSIX_SIGKILL = 9


def check_plausible_processes(records, platform):
    """Проверка правдоподобия перечня, разобранного по жёстким смещениям структуры ОС: pid > 0 и печатаемое имя у
    каждой записи; иначе смещения не сошлись с этой версией ОС — `ProcessListError`, а не мусор в перечне."""
    for pid, name, *_rest in records:
        if not isinstance(pid, int) or pid <= 0 or not isinstance(name, str) or not name.isprintable():
            raise ProcessListError(f'перечень процессов ({platform}): неправдоподобная запись pid={pid!r}, '
                                   f'имя={name!r} — смещения структуры ядра ОС не сошлись с этой версией')
    return records


class ProcessInspector:
    """База: два вопроса к ОС о процессах. Наследник реализует `is_alive` и `start_token`."""

    #: Имя платформы — для диагностики.
    platform = 'abstract'

    def is_alive(self, pid):
        """Существует ли процесс `pid` (зомби — мёртв)."""
        raise NotImplementedError

    def start_token(self, pid):
        """Жетон старта процесса `pid` (целое, единицы ОС) или `None`: процесса нет или ОС жетона не отдаёт."""
        raise NotImplementedError

    def list_processes(self, want_parent=False, want_path=False, want_command_line=False):
        """Процессы машины: кортеж записей `(pid, name, start, parent, path, command_line)`; `parent`, `path`,
        `command_line` — только по запросу, иначе `None`. База перечня не знает — пустой кортеж (не ошибка: платформа
        без перечня — не сбой)."""
        return ()

    def command_line(self, pid):
        """Командная строка процесса списком строк или `None`: ОС не отдаёт (база, Windows, macOS) или процесса нет."""
        return None

    def matches(self, pid, start_token):
        """Ручка жива: процесс есть и его жетон старта — тот же (переиспользованный pid — другой процесс)."""
        if start_token is None or not self.is_alive(pid):
            return False
        current = self.start_token(pid)
        if current is None:
            if self.is_alive(pid):
                raise ProcessControlUnsupportedError(f'{self.platform}: жетона старта нет — ручку процесса не сверить')
            return False
        return current == start_token

    def terminate(self, pid, start_token, hard):
        """Снять процесс по ручке: `True` — сигнал послан, `False` — ручка устарела."""
        raise ProcessControlUnsupportedError(f'{self.platform}: снятие процесса по ручке не поддерживается')

    def set_priority(self, pid, start_token, level):
        """Уровень приоритета (`PRIORITY_*`) по ручке: `True` — выставлен, `False` — ручка устарела."""
        raise ProcessControlUnsupportedError(f'{self.platform}: приоритет процесса не поддерживается')

    def set_affinity(self, pid, start_token, cpus):
        """Привязка к ядрам (номера) по ручке: `True` — выставлена, `False` — ручка устарела."""
        raise ProcessControlUnsupportedError(f'{self.platform}: привязка процесса к ядрам не поддерживается')

    def __repr__(self):
        return f'{type(self).__name__}(platform={self.platform!r})'


class PosixProcessInspector(ProcessInspector):
    """Общее для Unix: живость — сигнал 0. Жетона старта у «просто POSIX» нет (BSD и прочие) — только pid."""

    platform = 'posix'

    def is_alive(self, pid):
        if pid <= 0:
            return False
        if pid == os.getpid():
            return True
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True

    def start_token(self, pid):
        return None

    def terminate(self, pid, start_token, hard):
        if not self.matches(pid, start_token):
            return False
        try:
            os.kill(pid, POSIX_SIGKILL if hard else POSIX_SIGTERM)
        except ProcessLookupError:
            return False
        return True

    def set_priority(self, pid, start_token, level):
        if not self.matches(pid, start_token):
            return False
        try:
            os.setpriority(os.PRIO_PROCESS, pid, POSIX_NICE[level])
        except ProcessLookupError:
            return False
        return True


class LinuxProcessInspector(PosixProcessInspector):
    """Linux: `/proc/<pid>/stat` — состояние (зомби — мёртв) и поле 22 `starttime` (такты с загрузки системы)."""

    platform = 'linux'

    @staticmethod
    def _stat_fields(pid):
        try:
            with open(f'/proc/{pid}/stat', 'rb') as handle:
                stat = handle.read()
        except OSError:
            return None
        # После закрывающей скобки имени команды: поле 3 (состояние) — индекс 0, поле 22 (starttime) — индекс 19.
        return stat.rsplit(b')', 1)[-1].split()

    def is_alive(self, pid):
        if not super().is_alive(pid):
            return False
        if pid == os.getpid():
            return True
        fields = self._stat_fields(pid)
        return fields is None or not (fields and fields[0] == b'Z')

    def start_token(self, pid):
        fields = self._stat_fields(pid)
        if fields is None or len(fields) < 20:
            return None
        try:
            return int(fields[19])
        except ValueError:
            return None

    @staticmethod
    def _stat_record(pid):
        """`(name, start, parent)` из `/proc/<pid>/stat` одним чтением либо `None`, если процесс исчез."""
        try:
            with open(f'/proc/{pid}/stat', 'rb') as handle:
                stat = handle.read()
        except OSError:
            return None
        head, _, tail = stat.rpartition(b')')
        name = head.split(b'(', 1)[-1].decode('utf-8', 'replace')
        fields = tail.split()
        if not fields or fields[0] == b'Z':
            return None
        try:
            parent = int(fields[1])                              # поле 4 `ppid` — индекс 1 после состояния
            start = int(fields[19]) if len(fields) > 19 else None
        except ValueError:
            return None
        return name, start, parent

    def command_line(self, pid):
        try:
            with open(f'/proc/{pid}/cmdline', 'rb') as handle:
                raw = handle.read()
        except OSError:
            return None
        if not raw:
            return None                                          # ядро-поток или зомби: командной строки нет
        return [part.decode('utf-8', 'replace') for part in raw.rstrip(b'\0').split(b'\0')]

    def set_affinity(self, pid, start_token, cpus):
        if not self.matches(pid, start_token):
            return False
        try:
            os.sched_setaffinity(pid, cpus)
        except ProcessLookupError:
            return False
        return True

    def list_processes(self, want_parent=False, want_path=False, want_command_line=False):
        out = []
        try:
            entries = os.listdir('/proc')
        except OSError:
            return ()
        for entry in entries:
            if not entry.isdigit():
                continue
            pid = int(entry)
            record = self._stat_record(pid)
            if record is None:
                continue
            name, start, parent = record
            path = None
            if want_path:
                try:
                    path = os.readlink(f'/proc/{pid}/exe')
                except OSError:
                    path = None                                  # чужой процесс или ядро-поток: пути не видно
            out.append((pid, name, start, parent if want_parent else None, path,
                        self.command_line(pid) if want_command_line else None))
        return tuple(out)


class MacProcessInspector(PosixProcessInspector):
    """macOS: `sysctl(CTL_KERN, KERN_PROC, KERN_PROC_PID, pid)` → `kinfo_proc`; момент старта — `timeval` в начале
    `extern_proc` (поле `p_starttime`). Реализация не проверена в CI (CI — только Linux): при любой неожиданности
    жетон — `None`, и личность держится на одном pid."""

    platform = 'darwin'
    #: `sizeof(struct kinfo_proc)` на 64-битной macOS.
    _KINFO_PROC_SIZE = 648

    def __init__(self):
        self._libc = None
        self._guard = threading.Lock()

    def _sysctl(self):
        if self._libc is None:
            with self._guard:
                if self._libc is None:
                    import ctypes
                    import ctypes.util
                    self._libc = ctypes.CDLL(ctypes.util.find_library('c'), use_errno=True)
        return self._libc

    def start_token(self, pid):
        try:
            import ctypes
            libc = self._sysctl()
            mib = (ctypes.c_int * 4)(1, 14, 1, int(pid))        # CTL_KERN, KERN_PROC, KERN_PROC_PID
            buffer = ctypes.create_string_buffer(self._KINFO_PROC_SIZE)
            size = ctypes.c_size_t(self._KINFO_PROC_SIZE)
            if libc.sysctl(mib, 4, buffer, ctypes.byref(size), None, 0) != 0 or size.value == 0:
                return None
            seconds, microseconds = struct.unpack_from('qi', buffer.raw, 0)
            return seconds * 1_000_000 + microseconds
        except (OSError, AttributeError, struct.error):
            return None

    #: Смещения в `kinfo_proc` (64-битная macOS): `p_pid` внутри `extern_proc`, `p_comm` (MAXCOMLEN+1 = 17 байт),
    #: `e_ppid` внутри `eproc` (после `extern_proc` в 296 байт: `e_paddr`, `e_sess`, `e_pcred` (72), `e_ucred` (104),
    #: `e_vm` (64), затем `e_ppid`). Не проверено в CI: при любой неожиданности — пустой перечень.
    _P_PID_OFFSET = 40
    _P_COMM_OFFSET = 243
    _E_PPID_OFFSET = 296 + 8 + 8 + 72 + 104 + 64

    def list_processes(self, want_parent=False, want_path=False, want_command_line=False):
        try:
            import ctypes
            libc = self._sysctl()
            mib = (ctypes.c_int * 3)(1, 14, 0)                   # CTL_KERN, KERN_PROC, KERN_PROC_ALL
            size = ctypes.c_size_t(0)
            if libc.sysctl(mib, 3, None, ctypes.byref(size), None, 0) != 0 or size.value == 0:
                raise ProcessListError('перечень процессов (darwin): sysctl KERN_PROC_ALL не отдал размер')
            buffer = ctypes.create_string_buffer(size.value + self._KINFO_PROC_SIZE * 16)
            size = ctypes.c_size_t(len(buffer))
            if libc.sysctl(mib, 3, buffer, ctypes.byref(size), None, 0) != 0:
                raise ProcessListError('перечень процессов (darwin): sysctl KERN_PROC_ALL отказал')
            raw = buffer.raw[:size.value]
            out = []
            for offset in range(0, len(raw) - self._KINFO_PROC_SIZE + 1, self._KINFO_PROC_SIZE):
                seconds, microseconds = struct.unpack_from('qi', raw, offset)
                pid = struct.unpack_from('i', raw, offset + self._P_PID_OFFSET)[0]
                comm = raw[offset + self._P_COMM_OFFSET:offset + self._P_COMM_OFFSET + 17].split(b'\0', 1)[0]
                parent = struct.unpack_from('i', raw, offset + self._E_PPID_OFFSET)[0] if want_parent else None
                out.append((pid, comm.decode('utf-8', 'replace'), seconds * 1_000_000 + microseconds, parent, None,
                            None))
            return check_plausible_processes(tuple(item for item in out if item[0] != 0), 'darwin')  # pid 0 — kernel_task
        except ProcessListError:
            raise
        except (OSError, AttributeError, struct.error) as error:
            raise ProcessListError(f'перечень процессов (darwin) не получен: {type(error).__name__}: {error}') from error


class WindowsProcessInspector(ProcessInspector):
    """Windows: `OpenProcess` + `GetExitCodeProcess` (живость) и `GetProcessTimes` (время создания — жетон)."""

    platform = 'win32'
    _QUERY_LIMITED = 0x1000
    _STILL_ACTIVE = 259
    _ERROR_INVALID_PARAMETER = 87

    def _open(self, pid):
        import ctypes
        kernel32 = ctypes.windll.kernel32
        return kernel32, kernel32.OpenProcess(self._QUERY_LIMITED, False, int(pid))

    def is_alive(self, pid):
        if pid <= 0:
            return False
        if pid == os.getpid():
            return True
        import ctypes
        kernel32, handle = self._open(pid)
        if not handle:
            # Доступ запрещён — процесс есть; «неверный параметр» — такого pid нет.
            return kernel32.GetLastError() != self._ERROR_INVALID_PARAMETER
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True
            return code.value == self._STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)

    def start_token(self, pid):
        import ctypes
        kernel32, handle = self._open(pid)
        if not handle:
            return None
        try:
            creation, exited, kernel, user = (ctypes.c_ulonglong(), ctypes.c_ulonglong(), ctypes.c_ulonglong(),
                                              ctypes.c_ulonglong())
            if not kernel32.GetProcessTimes(handle, ctypes.byref(creation), ctypes.byref(exited),
                                            ctypes.byref(kernel), ctypes.byref(user)):
                return None
            return creation.value
        finally:
            kernel32.CloseHandle(handle)

    _TH32CS_SNAPPROCESS = 0x00000002
    _INVALID_HANDLE_VALUE = -1
    _MAX_PATH = 260

    def list_processes(self, want_parent=False, want_path=False, want_command_line=False):
        """Toolhelp32: снимок процессов → `PROCESSENTRY32W`; старт — `GetProcessTimes` по каждому pid, путь —
        `QueryFullProcessImageNameW` (чужие процессы без доступа — `None`)."""
        import ctypes
        from ctypes import wintypes

        class ProcessEntry(ctypes.Structure):
            _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD), ('th32ProcessID', wintypes.DWORD),
                        ('th32DefaultHeapID', ctypes.POINTER(ctypes.c_ulong)), ('th32ModuleID', wintypes.DWORD),
                        ('cntThreads', wintypes.DWORD), ('th32ParentProcessID', wintypes.DWORD),
                        ('pcPriClassBase', ctypes.c_long), ('dwFlags', wintypes.DWORD),
                        ('szExeFile', ctypes.c_wchar * self._MAX_PATH)]

        kernel32 = ctypes.windll.kernel32
        kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        snapshot = kernel32.CreateToolhelp32Snapshot(self._TH32CS_SNAPPROCESS, 0)
        if not snapshot or snapshot == self._INVALID_HANDLE_VALUE:
            return ()
        out = []
        try:
            entry = ProcessEntry()
            entry.dwSize = ctypes.sizeof(ProcessEntry)
            more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
            while more:
                pid = int(entry.th32ProcessID)
                parent = int(entry.th32ParentProcessID) if want_parent else None
                path = self._image_path(kernel32, pid) if want_path else None
                out.append((pid, entry.szExeFile, self.start_token(pid), parent, path, None))
                more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        finally:
            kernel32.CloseHandle(snapshot)
        return tuple(out)

    _TERMINATE = 0x0001
    _SET_INFORMATION = 0x0200
    #: Классы приоритета Windows по уровням (`SetPriorityClass`).
    _PRIORITY_CLASS = {PRIORITY_IDLE: 0x40, PRIORITY_BELOW_NORMAL: 0x4000, PRIORITY_NORMAL: 0x20,
                       PRIORITY_ABOVE_NORMAL: 0x8000, PRIORITY_HIGH: 0x80}
    #: Маска привязки — машинное слово: ядра с номером 64 и выше (группы процессоров) — не этой функцией.
    _AFFINITY_BITS = 64

    def _control(self, pid, start_token, rights, action):
        """Открыть процесс с правами `rights`, сверить жетон по той же ручке (гонки нет) и сделать `action(handle)`."""
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(rights | self._QUERY_LIMITED, False, int(pid))
        if not handle:
            if kernel32.GetLastError() == self._ERROR_INVALID_PARAMETER:
                return False                                     # такого pid нет
            raise ctypes.WinError()
        try:
            creation, exited, kernel, user = (ctypes.c_ulonglong(), ctypes.c_ulonglong(), ctypes.c_ulonglong(),
                                              ctypes.c_ulonglong())
            if not kernel32.GetProcessTimes(handle, ctypes.byref(creation), ctypes.byref(exited),
                                            ctypes.byref(kernel), ctypes.byref(user)):
                raise ctypes.WinError()
            code = ctypes.c_ulong()
            if creation.value != start_token or not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) \
                    or code.value != self._STILL_ACTIVE:
                return False
            if not action(kernel32, handle):
                raise ctypes.WinError()
            return True
        finally:
            kernel32.CloseHandle(handle)

    def terminate(self, pid, start_token, hard):
        if not hard:
            raise ProcessControlUnsupportedError('win32: мягкого снятия чужого процесса нет (сигнала завершения у '
                                                 'Windows нет, CTRL_BREAK доходит только до своей консоли) — hard=True')
        return self._control(pid, start_token, self._TERMINATE, lambda kernel32, handle: kernel32.TerminateProcess(handle, 1))

    def set_priority(self, pid, start_token, level):
        value = self._PRIORITY_CLASS[level]
        return self._control(pid, start_token, self._SET_INFORMATION,
                             lambda kernel32, handle: kernel32.SetPriorityClass(handle, value))

    def set_affinity(self, pid, start_token, cpus):
        if max(cpus) >= self._AFFINITY_BITS:
            raise ProcessControlUnsupportedError(f'win32: ядро {max(cpus)} вне маски привязки ({self._AFFINITY_BITS} ядер)')
        import ctypes
        mask = 0
        for cpu in cpus:
            mask |= 1 << cpu
        return self._control(pid, start_token, self._SET_INFORMATION,
                             lambda kernel32, handle: kernel32.SetProcessAffinityMask(handle, ctypes.c_size_t(mask)))

    def _image_path(self, kernel32, pid):
        import ctypes
        handle = kernel32.OpenProcess(self._QUERY_LIMITED, False, int(pid))
        if not handle:
            return None
        try:
            size = ctypes.c_ulong(0x8000)
            buffer = ctypes.create_unicode_buffer(size.value)
            if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                return None
            return buffer.value
        finally:
            kernel32.CloseHandle(handle)


_inspector = None
_inspector_guard = threading.Lock()


def _make_inspector():
    if sys.platform == 'win32':
        return WindowsProcessInspector()
    if sys.platform.startswith('linux'):
        return LinuxProcessInspector()
    if sys.platform == 'darwin':
        return MacProcessInspector()
    return PosixProcessInspector()


def process_inspector():
    """Фабрика: экземпляр для текущей ОС, один на процесс."""
    global _inspector
    inspector = _inspector
    if inspector is None:
        with _inspector_guard:
            if _inspector is None:
                _inspector = _make_inspector()
            inspector = _inspector
    return inspector
