# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
StripedFileSystem — Фаза B локов (Этап 8): параллелизм непересекающихся файлов.

Два яруса:
  - ЛОК МЕТАДАННЫХ (RW): FAT/FSInfo/директории. Держится КРАТКО — только на фазу
    правки метаданных (выделение/освобождение цепочки, обновление директорной
    записи).
  - N ПОЛОСАТЫХ ЛОКОВ ДАННЫХ (RW): по хешу нормализованного пути. Держатся на ВЕСЬ
    срок операции — сериализуют доступ к ОДНОМУ файлу, но разные файлы (разные
    полосы) идут параллельно на фазе данных.

Протокол (строгий порядок полоса -> метаданные, метаданные всегда внутренний):
  read_file:  полоса.R -> {метаданные.R: снять цепочку} -> читать данные -> отпустить.
  write_file: полоса.W -> {метаданные.W: освободить/выделить/обновить запись}
                       -> писать данные -> отпустить.
  remove:     полоса.W -> {метаданные.W: удалить запись + освободить цепочку}.
  mkdir/rmdir/rename/listdir/stat/…: только метаданные (полоса не нужна).

Дедлок исключён: все берут полосу ПЕРЕД метаданными, метаданные — единственный
внутренний лок. Корректность без транзакций: цепочка файла стабильна, пока держим
его полосу (правки того же файла сериализованы полосой); правки FAT — только под
локом метаданных; фаза данных читает лишь СВОИ (стабильные) записи FAT.
"""

import zlib


class StripedFileSystem:
    def __init__(self, fs, meta_lock, stripe_locks, guard):
        self._fs = fs
        self._meta = meta_lock            # locks.DiskLock (метаданные)
        self._stripes = stripe_locks      # list[locks.DiskLock]
        self._guard = guard               # VirtualDisk._guarded

    def _stripe(self, path):
        key = self._fs.norm(path).encode("utf-8", "replace")
        return self._stripes[zlib.crc32(key) % len(self._stripes)]

    # --- файлы: полоса на весь срок + метаданные кратко ---

    def read_file(self, path, budget=None):
        def op():
            st = self._stripe(path)
            b = self._fs._live_budget(budget)     # одно существо на операцию (§8/§20)
            with st.read():
                with self._meta.read():
                    clusters, size = self._fs.resolve_read(path, budget=b)
                return self._fs.read_clusters(clusters, size, budget=b)
        return self._guard(op)

    def write_file(self, path, data, budget=None):
        def op():
            st = self._stripe(path)
            b = self._fs._live_budget(budget)
            with st.write():
                with self._meta.write():
                    first = self._fs.write_meta(path, len(data))
                self._fs.write_data(first, data, budget=b)
        return self._guard(op)

    def remove(self, path):
        def op():
            with self._stripe(path).write():
                with self._meta.write():
                    self._fs.remove(path)
        return self._guard(op)

    # --- директории/метаданные: только лок метаданных ---

    def _meta_read(self, fn, *a):
        def op():
            with self._meta.read():
                return fn(*a)
        return self._guard(op)

    def _meta_write(self, fn, *a):
        def op():
            with self._meta.write():
                return fn(*a)
        return self._guard(op)

    def listdir(self, path="/"):
        return self._meta_read(self._fs.listdir, path)

    def exists(self, path):
        return self._meta_read(self._fs.exists, path)

    def isdir(self, path):
        return self._meta_read(self._fs.isdir, path)

    def stat(self, path):
        return self._meta_read(self._fs.stat, path)

    def mkdir(self, path):
        return self._meta_write(self._fs.mkdir, path)

    def makedirs(self, path):
        return self._meta_write(self._fs.makedirs, path)

    def rmdir(self, path):
        return self._meta_write(self._fs.rmdir, path)

    def rename(self, src, dst):
        # rename файла/папки — правка метаданных; данные не трогаются, поэтому
        # держателям полос это не мешает (их данные консистентны)
        return self._meta_write(self._fs.rename, src, dst)
