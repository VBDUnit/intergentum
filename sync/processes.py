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
(так сюда лягут, например, путь исполняемого файла, родитель, ресурсы процесса).

Платформенные ветки и `ctypes` — норма слоя (арх 006). Прямые вызовы ОС здесь легальны: этот модуль вместе с
`sync/os_world.py` — белый список мира слоя (линтер `sync_world_outside_provider`); остальной слой спрашивает
`World`.
"""
import os
import struct
import sys
import threading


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
