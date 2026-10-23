# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
SharedRegion — владение блоком разделяемой памяти (сервер/клиент) через дверь хоста.

Раскладка: [control CONTROL_SIZE][meta meta_size][volume volume_size].
  - control — служебное рантайм-состояние (крипто-параметры, отпечаток ключа,
    поколение/hiwater, флаг «подозрительного» тома);
  - meta    — пер-кластерные метаданные (version/tag) для шифрования/целостности;
  - volume  — образ FAT32.

Сам сегмент создаёт/подключает/удаляет дверь (host.segment_*); регион держит один
базовый memoryview над буфером двери и отдаёт срезы. Перед segment_close все
memoryview обязаны быть отпущены (иначе буфер не закрыть).
"""

from . import layout
from .host import get_host
from .errors import RegionError


class SharedRegion:
    def __init__(self, host, buffer, name, meta_size, volume_size, *, is_server):
        self._host = host
        self._buf = buffer
        self._name = name
        self._meta_size = meta_size
        self._volume_size = volume_size
        self._is_server = is_server
        self._base = memoryview(buffer)
        self._closed = False

    @staticmethod
    def total_size(meta_size, volume_size):
        return layout.CONTROL_SIZE + meta_size + volume_size

    # --- фабрики ---

    @classmethod
    def create_server(cls, name, meta_size, volume_size):
        host = get_host()
        total = cls.total_size(meta_size, volume_size)
        try:
            buf = host.segment_create(name, total)
        except FileExistsError as e:
            raise RegionError("segment %r already exists" % name) from e
        except OSError as e:
            raise RegionError("cannot create segment %r: %s" % (name, e)) from e
        if len(buf) < total:
            host.segment_close(buf)
            host.segment_unlink(name)
            raise RegionError("host returned a %d-byte segment, %d requested"
                              % (len(buf), total))
        return cls(host, buf, name, meta_size, volume_size, is_server=True)

    @classmethod
    def attach_client(cls, name, meta_size, volume_size):
        host = get_host()
        total = cls.total_size(meta_size, volume_size)
        try:
            buf = host.segment_attach(name, total)
        except FileNotFoundError as e:
            raise RegionError("segment %r not found (disk destroyed?)" % name) from e
        except OSError as e:
            raise RegionError("cannot attach to segment %r: %s" % (name, e)) from e
        if len(buf) < total:
            host.segment_close(buf)
            raise RegionError("segment %r is %d bytes, handle expects %d"
                              % (name, len(buf), total))
        return cls(host, buf, name, meta_size, volume_size, is_server=False)

    # --- доступ ---

    @property
    def host(self):
        return self._host

    @property
    def name(self):
        return self._name

    @property
    def size(self):
        return self.total_size(self._meta_size, self._volume_size)

    @property
    def meta_size(self):
        return self._meta_size

    @property
    def volume_size(self):
        return self._volume_size

    @property
    def is_server(self):
        return self._is_server

    @property
    def buffer(self):
        """Буфер двери (для memory_lock/unlock)."""
        return self._buf

    def control_view(self):
        """writable memoryview control-области [0, CONTROL_SIZE)."""
        return self._base[:layout.CONTROL_SIZE]

    def meta_view(self):
        """writable memoryview региона метаданных (может быть пустым)."""
        a = layout.CONTROL_SIZE
        return self._base[a:a + self._meta_size]

    def volume_view(self):
        """writable memoryview тома."""
        a = layout.CONTROL_SIZE + self._meta_size
        return self._base[a:a + self._volume_size]

    # --- время жизни ---

    def close(self):
        """Отцепиться (все срезы, выданные наружу, вызывающий отпускает ДО close)."""
        if self._closed:
            return
        self._closed = True
        self._base.release()
        self._host.segment_close(self._buf)

    def unlink(self):
        """Отвязать сегмент от имени. Право на это (владелец диска) проверяет
        VirtualDisk.destroy: роль владельца передаётся между процессами."""
        self._host.segment_unlink(self._name)
