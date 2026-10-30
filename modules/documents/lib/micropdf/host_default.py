# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""host_default — дверь хоста по умолчанию на stdlib (контракт —
host.HostMethods). Единственное место либы, которое касается внешнего
мира: файловая система, окружение, реестр Windows, соседние библиотеки,
замки потоков, предупреждения. Грузится лениво (host.get_host).

Ручка соседних библиотек: OsHost(siblings=True) — искать рядом: соседний
пакет того же родителя (папка либ модуля), затем библиотека верхнего
уровня по имени (обычный Python); siblings=False — не искать.
"""

import io
import os
import re
import sys
import threading
import warnings


class OsHost(object):
    """Дверь по умолчанию: файловая система и окружение текущей ОС."""

    def __init__(self, siblings=True):
        self.siblings = siblings
        self._locks = {}
        self._locks_guard = threading.Lock()

    def platform(self):
        p = sys.platform
        if p.startswith("win"):
            return "windows"
        if p == "darwin":
            return "darwin"
        if p.startswith("linux"):
            return "linux"
        return p

    def env(self, name):
        return os.environ.get(name)

    def home(self):
        return os.path.expanduser("~")

    def list_dir(self, path):
        try:
            with os.scandir(path) as it:
                out = []
                for e in it:
                    try:
                        out.append((e.name, e.is_dir(), e.is_file()))
                    except OSError:
                        continue
                return out
        except OSError:
            return []

    def real_path(self, path):
        try:
            return os.path.realpath(path)
        except (OSError, ValueError):
            return path

    def stat(self, path):
        try:
            st = os.stat(path)
        except (OSError, ValueError):
            return None
        return (st.st_size, int(st.st_mtime))

    def read_bytes(self, path, offset=0, length=None):
        with io.open(path, "rb") as f:
            if offset:
                f.seek(offset)
            return f.read() if length is None else f.read(length)

    def font_registry(self):
        """Шрифты из реестра Windows (HKLM и HKCU, ключ
        SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion\\Fonts — документация
        Microsoft): имя значения -> файл (имя в папке Fonts или полный путь)."""
        if self.platform() != "windows":
            return []
        try:
            import winreg
        except ImportError:
            return []
        out = []
        key_path = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"
        fonts_dir = os.path.join(os.environ.get("WINDIR", r"C:\Windows"),
                                 "Fonts")
        for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                key = winreg.OpenKey(root, key_path)
            except OSError:
                continue
            try:
                i = 0
                while True:
                    try:
                        name, value, _ = winreg.EnumValue(key, i)
                    except OSError:
                        break
                    i += 1
                    if isinstance(value, str) and value:
                        path = value if os.path.isabs(value) \
                            else os.path.join(fonts_dir, value)
                        out.append((name, path))
            finally:
                winreg.CloseKey(key)
        return out

    def library(self, name):
        """Соседняя библиотека: импорты СТАТИЧЕСКИЕ, по известным именам."""
        if not self.siblings:
            return None
        if name == "microimg":
            try:
                from .. import microimg as mod
            except ImportError:
                try:
                    import microimg as mod
                except ImportError:
                    return None
            return mod
        if name == "microplotlib":
            try:
                from .. import microplotlib as mod
            except ImportError:
                try:
                    import microplotlib as mod
                except ImportError:
                    return None
            return mod
        if name == "microdocx":
            try:
                from .. import microdocx as mod
            except ImportError:
                try:
                    import microdocx as mod
                except ImportError:
                    return None
            return mod
        return None

    def warn(self, warning):
        """Стандартный механизм Python: хозяин управляет им фильтрами
        warnings (по умолчанию — строка в stderr)."""
        warnings.warn(warning, stacklevel=4)

    def regex(self, pattern, flags=0):
        """Шаблон вызывающего — стандартным re (вне системы доверенный)."""
        return re.compile(pattern, flags)

    def lock(self, name):
        """Именованный повторно входимый замок (один на имя)."""
        with self._locks_guard:
            lock = self._locks.get(name)
            if lock is None:
                lock = self._locks[name] = threading.RLock()
            return lock


#: Дверь по умолчанию (создаётся при импорте ЭТОГО модуля — лениво).
DEFAULT_HOST = OsHost()
