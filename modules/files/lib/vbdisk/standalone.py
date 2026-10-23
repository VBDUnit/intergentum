# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""
Помощники для АВТОНОМНОГО использования либы (вне системы-хозяина).

Основной код пакета этот модуль НЕ импортирует: внутри системы реальными файлами,
периодичностью и фоновыми потоками распоряжается хозяин своими средствами. Здесь —
прямые обращения к реальной ФС и threading, ровно то, что раньше жило в самой либе:

  copy_in / copy_out      — перенос файла/дерева между реальной ФС и томом
                            (бывший vbdisk.transfer, без async-обёрток);
  write_file_atomic       — атомарная запись байтов в файл с ротацией .bak;
  read_file_bytes         — прочитать файл целиком (для import_image/restore_*);
  save_snapshot_file      — disk.snapshot() -> атомарно в файл;
  AutoSnapshot            — фоновый автодамп раз в period секунд (по умолчанию выкл).

Использование: `from vbdisk import standalone`.
"""

import os
import threading

from .errors import VBDiskError


# =====================================================================
#  Файлы
# =====================================================================

def read_file_bytes(path) -> bytes:
    """Прочитать файл целиком."""
    with open(path, "rb") as f:
        return f.read()


def write_file_atomic(path, blob, keep_backup=True) -> None:
    """Атомарная запись: tmp -> fsync -> (прошлый path -> path.bak) -> os.replace.
    Перезапуск никогда не увидит полу-записанный файл; .bak — откат на случай сбоя."""
    path = os.fspath(path)
    tmp = "%s.tmp.%d" % (path, os.getpid())
    with open(tmp, "wb") as f:
        f.write(blob)
        f.flush()
        os.fsync(f.fileno())
    if keep_backup and os.path.exists(path):
        os.replace(path, path + ".bak")   # прошлый -> .bak (replace перетирает старый .bak)
    os.replace(tmp, path)                 # атомарная публикация нового


def save_snapshot_file(disk, path, keep_backup=True) -> None:
    """Снять снапшот диска и атомарно записать его в файл (с ротацией .bak)."""
    write_file_atomic(path, disk.snapshot(), keep_backup=keep_backup)


# =====================================================================
#  Перенос реальная ФС <-> том
# =====================================================================
#
# fs — файловый API диска (disk.fs) или сессия (disk.open()).
# Колбек прогресса: progress(done_bytes, total_bytes, current_name). Файловый API
# пишет/читает файл целиком, поэтому прогресс пофайловый.

def _host_tree_size(host_path):
    if os.path.isfile(host_path):
        return os.path.getsize(host_path)
    total = 0
    for root, _dirs, files in os.walk(host_path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except FileNotFoundError:
                pass   # файл исчез во время подсчёта — оценка прогресса без него
    return total


def _disk_tree_size(fs, disk_path):
    if not fs.isdir(disk_path):
        return fs.stat(disk_path)["size"]
    total = 0
    stack = [disk_path]
    while stack:
        d = stack.pop()
        for name in fs.listdir(d):
            p = d.rstrip("/") + "/" + name
            if fs.isdir(p):
                stack.append(p)
            else:
                total += fs.stat(p)["size"]
    return total


class _Progress:
    def __init__(self, cb, total):
        self.cb = cb
        self.total = total
        self.done = 0

    def advance(self, n, name):
        self.done += n
        if self.cb:
            self.cb(self.done, self.total, name)


def copy_in(fs, host_path, disk_path, progress=None):
    """Скопировать файл/дерево с реальной ФС на виртуальный диск. -> байт скопировано."""
    p = _Progress(progress, _host_tree_size(host_path))
    _copy_in(fs, host_path, disk_path, p)
    return p.done


def _copy_in(fs, host_path, disk_path, p):
    if os.path.isdir(host_path):
        if not fs.exists(disk_path):
            fs.makedirs(disk_path)
        for name in sorted(os.listdir(host_path)):
            _copy_in(fs, os.path.join(host_path, name),
                     disk_path.rstrip("/") + "/" + name, p)
    else:
        data = read_file_bytes(host_path)
        fs.write_file(disk_path, data)
        p.advance(len(data), disk_path)


def copy_out(fs, disk_path, host_path, progress=None):
    """Скопировать файл/дерево с виртуального диска на реальную ФС. -> байт скопировано."""
    p = _Progress(progress, _disk_tree_size(fs, disk_path))
    _copy_out(fs, disk_path, host_path, p)
    return p.done


def _copy_out(fs, disk_path, host_path, p):
    if fs.isdir(disk_path):
        os.makedirs(host_path, exist_ok=True)
        for name in sorted(fs.listdir(disk_path)):
            _copy_out(fs, disk_path.rstrip("/") + "/" + name,
                      os.path.join(host_path, name), p)
    else:
        data = fs.read_file(disk_path)
        with open(host_path, "wb") as f:
            f.write(data)
        p.advance(len(data), host_path)


# =====================================================================
#  Фоновый автодамп
# =====================================================================

class AutoSnapshot:
    """Фоновый автодамп раз в period секунд в файл path. По умолчанию ВЫКЛючен —
    создать и вызвать start(). Тело — disk.snapshot() + write_file_atomic.

    Ошибка снапшота/записи останавливает цикл; она НЕ глотается: stop() поднимает
    её у владельца (и она видна в .error до этого)."""

    def __init__(self, disk, path, period=60.0):
        self._disk = disk
        self._path = path
        self._period = float(period)
        self._stop = threading.Event()
        self._thread = None
        self.error = None
        self.count = 0

    def start(self):
        if self._thread is None:
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="vbdisk-autosnap",
                                            daemon=True)
            self._thread.start()
        return self

    def _run(self):
        while not self._stop.wait(self._period):
            try:
                save_snapshot_file(self._disk, self._path)
            except (VBDiskError, OSError) as e:
                self.error = e         # отдаём владельцу через stop()
                return
            self.count += 1

    def stop(self, timeout=5.0):
        """Остановить фон; если цикл упал — поднять его ошибку здесь."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None
        if self.error is not None:
            err, self.error = self.error, None
            raise err

    def __enter__(self):
        return self.start()

    def __exit__(self, *a):
        self.stop()
        return False
