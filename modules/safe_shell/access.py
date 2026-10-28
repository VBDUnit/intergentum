# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Доступ команд к файлам (протокол `safeshell.commands.base.Access` и `lstat` для обёртки правил) — над актами.

Команды обращаются к файлам только через этот объект, и только через обёртку правил библиотеки (`Guarded`): она
достраивает путь агента до абсолютного, сверяет с перечнем разрешённых путей прогона, запрещает ссылки — и только
тогда зовёт сюда. Здесь — ровно обращение наружу, актами `fs.*` по имени у менеджера (кто их завёл — ядро или модуль
работы с файлами, затеняющий их ради лентовых точек `/mnt/*`, — оболочке знать не надо).

Протокол библиотеки синхронный, акты — синхронные двойники. Ответ ОС (`OSError` и наследники) летит как есть:
обёртка и команда сами скажут агенту «нет такого файла» тем же текстом, что настоящая утилита."""
import os

from kernel.acts import names as act_names


#: Вид имени у акта ядра → вид у слоя правил либы (остальные совпадают: `file`, `link`, `other`).
LINK_KINDS = {'dir': 'directory'}


class FsAccess:
    def __init__(self, ctx, copy_window):
        self._ctx = ctx
        self._window = copy_window

    def _run(self, name, *args):
        return self._ctx.kernel_get_act_atomic(name).run(*args).value

    def read(self, path, offset=0, size=None):
        return self._run(act_names.FS_BINARY_READ_ACT_NAME, path, offset, size)

    def write(self, path, data, append=False):
        if append:
            self._run(act_names.FS_FILE_APPEND_ACT_NAME, path, bytes(data))
        else:
            self._run(act_names.FS_FILE_WRITE_ACT_NAME, path, bytes(data))
        return None

    def listing(self, path):
        return sorted(entry.name for entry in self._run(act_names.FS_DIR_LIST_ACT_NAME, path))

    def info(self, path):
        """Сведения об имени (с разыменованием ссылок) либо `None` — имени нет."""
        try:
            details = self._run(act_names.FS_FILE_INFO_ACT_NAME, path)
        except FileNotFoundError:
            return None
        return {'name': os.path.basename(path.rstrip('/')) or path, 'directory': details.is_dir,
                'size': details.size, 'modified': details.modified.timestamp()}

    def lstat(self, path):
        """Вид имени и число его имён без разыменования ссылок (базовый акт ядра `fs.file.link_info`) либо `None` —
        имени нет. Вид ядра `dir` слой правил либы зовёт `directory`."""
        found = self._run(act_names.FS_FILE_LINK_INFO_ACT_NAME, path)
        if found is None:
            return None
        return {'kind': LINK_KINDS.get(found.kind, found.kind), 'names': found.links}

    def make_directory(self, path, parents=False):
        self._run(act_names.FS_DIR_CREATE_ACT_NAME, path, parents)
        return None

    def move(self, source, destination):
        self._run(act_names.FS_FILE_RENAME_ACT_NAME, source, destination)
        return None

    def _copy_file(self, source, destination):
        """Файл — окнами `[limits].copy_window_bytes`: первое окно перезаписывает цель, дальше — дописывание; большой
        файл в память целиком не поднимается."""
        offset = 0
        while True:
            piece = bytes(self._run(act_names.FS_BINARY_READ_ACT_NAME, source, offset, self._window))
            if offset == 0:
                self._run(act_names.FS_BINARY_WRITE_ACT_NAME, destination, piece, True)
            elif piece:
                self._run(act_names.FS_BINARY_APPEND_ACT_NAME, destination, piece)
            offset += len(piece)
            if len(piece) < self._window:
                return

    def copy(self, source, destination, recursive=False):
        """Копия файла — чтение и запись актами; папки (только при `recursive`) — обходом: актов копирования нет."""
        details = self.info(source)
        if details is None:
            raise FileNotFoundError(2, 'No such file or directory', source)
        if not details['directory']:
            self._copy_file(source, destination)
            return None
        if not recursive:
            raise IsADirectoryError(21, 'Is a directory', source)
        self._run(act_names.FS_DIR_CREATE_ACT_NAME, destination, False)
        for name in self.listing(source):
            self.copy(source.rstrip('/') + '/' + name, destination.rstrip('/') + '/' + name, True)
        return None

    def remove(self, path, recursive=False):
        details = self.info(path)
        if details is not None and details['directory']:
            self._run(act_names.FS_DIR_DELETE_ACT_NAME, path, recursive)
        else:
            self._run(act_names.FS_FILE_DELETE_ACT_NAME, path)
        return None
