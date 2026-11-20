# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Доступ команд к файлам (протокол `safeshell.commands.base.Access` и `lstat` для обёртки правил) — над актами.

Команды обращаются к файлам только через этот объект, и только через обёртку правил библиотеки (`Guarded`): она
достраивает путь агента до абсолютного, сверяет с перечнем разрешённых путей прогона, запрещает ссылки — и только
тогда зовёт сюда. Здесь — ровно обращение наружу, актами `fs.*` по имени у менеджера (кто их завёл — ядро или модуль
работы с файлами, затеняющий их ради лентовых точек `/mnt/*`, — оболочке знать не надо).

**Папка системных шрифтов ОС** (решение владельца 03.11, `fonts`): всё, что текстом лежит в ней, идёт только через
дверь шрифтов — сначала её проверка (файл шрифта, без подкаталогов на Windows и macOS, ссылки — после разыменования),
потом мир; любая запись туда — отказ «доступ запрещён». Обёртке правил дверь показывает разыменованный вид: допущенный
файл — обычный файл (ссылки внутри папки обёртка иначе отвергла бы), недопущенное — «нет такого имени».

Протокол библиотеки синхронный, акты — синхронные двойники. Ответ ОС (`OSError` и наследники) летит как есть:
обёртка и команда сами скажут агенту «нет такого файла» тем же текстом, что настоящая утилита."""
import errno
import os

from kernel.acts import names as act_names
from kernel.acts.errors import ActNotRegisteredError
from modules.safe_shell.fonts import LINK_READ_ACT_NAME
from modules.safe_shell.progress import CURRENT


#: Вид имени у акта ядра → вид у слоя правил либы (остальные совпадают: `file`, `link`, `other`).
LINK_KINDS = {'dir': 'directory'}
NANOSECONDS = 1_000_000_000


#: Вид имени у двери шрифтов → вид у слоя правил либы.
FONT_KINDS = {'file': 'file', 'dir': 'directory'}


class FsAccess:
    def __init__(self, ctx, copy_window, fonts=None):
        self._ctx = ctx
        self._window = copy_window
        self._fonts = fonts

    def _run(self, name, *args):
        return self._ctx.kernel_get_act_atomic(name).run(*args).value

    def report_progress(self, command, phase, done, total=None):
        progress = CURRENT.get()
        if progress is not None:
            progress.report(command, phase, done, total)

    def _font(self, path):
        """Путь текстом лежит в папке шрифтов ОС — с ним говорит только дверь шрифтов."""
        return self._fonts is not None and isinstance(path, str) and self._fonts.covers(path)

    def _no_font_write(self, *paths):
        for path in paths:
            if self._font(path):
                self._fonts.refuse_write(path)

    def _font_details(self, path):
        """Вид и сведения имени в папке шрифтов, как их видит дверь: `('file', размер, время)`, `('dir', 0, время)`
        либо `None` — для команд такого имени нет."""
        try:
            size, mtime_ns = self._fonts.stat(path)
            return 'file', size, mtime_ns
        except OSError:
            pass
        try:
            return 'dir', 0, self._fonts.dir_mtime(path)
        except OSError:
            return None

    def read(self, path, offset=0, size=None):
        if self._font(path):
            return self._fonts.read(path, offset, size)
        return self._run(act_names.FS_BINARY_READ_ACT_NAME, path, offset, size)

    def write(self, path, data, append=False):
        self._no_font_write(path)
        if append:
            self._run(act_names.FS_FILE_APPEND_ACT_NAME, path, bytes(data))
        else:
            self._run(act_names.FS_FILE_WRITE_ACT_NAME, path, bytes(data))
        return None

    def listing(self, path):
        if self._font(path):
            return [name for name, _kind, _real in self._fonts.list_dir(path)]
        return sorted(entry.name for entry in self._run(act_names.FS_DIR_LIST_ACT_NAME, path))

    def info(self, path):
        """Сведения об имени (с разыменованием ссылок) либо `None` — имени нет."""
        if self._font(path):
            found = self._font_details(path)
            if found is None:
                return None
            kind, size, mtime_ns = found
            return {'name': os.path.basename(path.rstrip('/')) or path, 'directory': kind == 'dir', 'size': size,
                    'modified': mtime_ns / NANOSECONDS}
        try:
            details = self._run(act_names.FS_FILE_INFO_ACT_NAME, path)
        except FileNotFoundError:
            return None
        return {'name': os.path.basename(path.rstrip('/')) or path, 'directory': details.is_dir,
                'size': details.size, 'modified': details.modified.timestamp()}

    def lstat(self, path):
        """Вид имени и число его имён без разыменования ссылок (базовый акт ядра `fs.file.link_info`) либо `None` —
        имени нет. Вид ядра `dir` слой правил либы зовёт `directory`. В папке шрифтов — разыменованный вид двери."""
        if self._font(path):
            found = self._font_details(path)
            if found is None:
                return None
            names = self._fonts.names(path) if found[0] == 'file' else 1   # настоящее число имён файла шрифта
            return {'kind': FONT_KINDS[found[0]], 'names': names}
        found = self._run(act_names.FS_FILE_LINK_INFO_ACT_NAME, path)
        if found is None:
            return None
        return {'kind': LINK_KINDS.get(found.kind, found.kind), 'names': found.links}

    def readlink(self, path):
        """Цель символической ссылки, как она записана (нужна обёртке правил при режиме ссылок `deny_except`: по
        ссылке в папке-исключении идут и пускают, только если цель разрешена) — актом `fs.link.read` модуля работы с
        файлами (арх files §10; у ядра цели ссылки нет — `fs.file.link_info` говорит только «это ссылка»). Модуля нет
        или имя не ссылка — `OSError`: обёртка такую ссылку отвергает. В папке шрифтов ссылок для команд нет: дверь
        показывает разыменованный вид."""
        if self._font(path):
            raise OSError(errno.EINVAL, 'Invalid argument', path)
        try:
            act = self._ctx.kernel_get_act_atomic(LINK_READ_ACT_NAME)
        except ActNotRegisteredError:
            raise OSError(errno.ENOSYS, 'symbolic link targets cannot be read here', path) from None
        target = act.run(path).value
        if target is None:
            raise OSError(errno.EINVAL, 'Invalid argument', path)
        return target

    def make_directory(self, path, parents=False):
        self._no_font_write(path)
        self._run(act_names.FS_DIR_CREATE_ACT_NAME, path, parents)
        return None

    def move(self, source, destination):
        self._no_font_write(source, destination)
        self._run(act_names.FS_FILE_RENAME_ACT_NAME, source, destination)
        return None

    def _copy_file(self, source, destination):
        """Файл — окнами `[limits].copy_window_bytes`: первое окно перезаписывает цель, дальше — дописывание; большой
        файл в память целиком не поднимается."""
        parent, _, _ = destination.rpartition('/')
        if parent.startswith('/mnt/attachments_in_feed_as_files/') and parent.count('/') == 3:
            self.write(destination, self.read(source))
            return
        offset = 0
        while True:
            piece = bytes(self.read(source, offset, self._window))
            if offset == 0:
                self._run(act_names.FS_BINARY_WRITE_ACT_NAME, destination, piece, True)
            elif piece:
                self._run(act_names.FS_BINARY_APPEND_ACT_NAME, destination, piece)
            offset += len(piece)
            if len(piece) < self._window:
                return

    def copy(self, source, destination, recursive=False):
        """Копия файла — чтение и запись актами; папки (только при `recursive`) — обходом: актов копирования нет.
        Источник в папке шрифтов читается дверью шрифтов; цель там — отказ."""
        self._no_font_write(destination)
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
        self._no_font_write(path)
        details = self.info(path)
        if details is not None and details['directory']:
            self._run(act_names.FS_DIR_DELETE_ACT_NAME, path, recursive)
        else:
            self._run(act_names.FS_FILE_DELETE_ACT_NAME, path)
        return None
