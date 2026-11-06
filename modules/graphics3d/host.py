# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дверь хоста либы `micro3d` (арх §3.1–§3.2; контракт — `lib/micro3d/core/host.py`) и в процессе системы, и в
воркере пула.

Либа выходит к миру за своими аргументами только ради шрифтов. Шрифты ОС — **только дверью шрифтов**
(`lib/fontgate`, решение владельца 03.11): чтение, файл шрифта (`.ttf`, `.otf`, `.ttc`, `.otc`), одна папка системных
шрифтов ОС (Linux — вглубь `/usr/share/fonts` со сверкой пути после разыменования ссылок; Windows и macOS — без
подкаталогов). Контракт двери micro3d — тот же, что у microimg (`font_dirs`, `scan_dir`, `dir_mtime`, `open_file`,
`real_path`; перенос устройства двери microimg), поэтому файловую часть даёт готовая `fontgate.MicroimgDoor`, а не
своя копия (плашка п.18).

Сверх файлов у двери — только настройка и платформа (`setting`, `platform`). **Записи нет** (у базы нет
`write_file`: `save` либы модуль не зовёт, а без метода либа отказывает), часов нет (`render_progressive(seconds=)`
модуль не зовёт, арх §3.1).

- В процессе системы мир двери шрифтов — акты `fs.*` (`modules.images.host.ActsWorld` — образец; здесь своя копия
  того же мира: модуль не импортирует чужой модуль), платформа — атомарным актом `sys.platform`.
- В воркере пула (сторона без ядра) — тот же фильтр прямо в ОС (`fontgate.os_gate`, код внешней среды либы); ставит
  общий предок пуловых сеансов (`libdoor.install`). Часть без файлов (`BaseHost`) — там же: этот файл тянет акты
  ядра и в воркер не грузится."""
from kernel.acts import names as act_names
from kernel.acts.errors import ActNotRegisteredError
from kernel.acts.results import LINK_KIND_DIR, LINK_KIND_FILE, LINK_KIND_OTHER, LINK_KIND_SYMLINK
from modules.graphics3d.libdoor import BaseHost
from modules.graphics3d.lib import fontgate

#: Акт модуля работы с файлами «цель символической ссылки» (арх files §10 `fs.link.read`).
LINK_READ_ACT_NAME = 'fs.link.read'
#: Переменная окружения с папкой Windows (папка шрифтов — `%WINDIR%\Fonts`, решение владельца 03.11).
WINDIR_VARIABLE = 'WINDIR'
LINK_KINDS = {LINK_KIND_FILE: fontgate.FILE, LINK_KIND_DIR: fontgate.DIR, LINK_KIND_SYMLINK: fontgate.LINK,
              LINK_KIND_OTHER: fontgate.OTHER}
NANOSECONDS = 1_000_000_000
#: Потолок файла шрифта при чтении целиком (CJK-коллекции .ttc — десятки мегабайт); действует меньшее из этого и
#: потолка ядра `fs_read_protected_max_bytes`.
FONT_FILE_MAX_BYTES = 64 * 1024 * 1024


class ActsWorld:
    """Мир двери шрифтов в процессе системы — синхронными актами `fs.*` по имени. Путь сюда приходит только после
    проверки двери."""

    def __init__(self, ctx):
        self._ctx = ctx

    def _run(self, name, *args):
        return self._ctx.kernel_get_act_atomic(name).run(*args).value

    def link_kind(self, path):
        found = self._run(act_names.FS_FILE_LINK_INFO_ACT_NAME, path)
        return None if found is None else LINK_KINDS.get(found.kind, fontgate.OTHER)

    def read_link(self, path):
        try:
            act = self._ctx.kernel_get_act_atomic(LINK_READ_ACT_NAME)
        except ActNotRegisteredError:
            return None                 # модуля работы с файлами нет: ссылку разыменовать нечем — дверь её отвергнет
        return act.run(path).value

    def list_names(self, path):
        return [entry.name for entry in self._run(act_names.FS_DIR_LIST_ACT_NAME, path)]

    def stat(self, path):
        info = self._run(act_names.FS_FILE_INFO_ACT_NAME, path)
        return info.size, int(info.modified.timestamp() * NANOSECONDS)

    def names(self, path):
        found = self._run(act_names.FS_FILE_LINK_INFO_ACT_NAME, path)
        if found is None:
            raise FileNotFoundError(2, 'No such file or directory', path)
        return found.links

    def dir_mtime(self, path):
        return int(self._run(act_names.FS_FILE_INFO_ACT_NAME, path).modified.timestamp() * NANOSECONDS)

    def read(self, path, offset=0, size=None):
        if offset == 0 and size is None:
            # Файл целиком — защищённым чтением ядра: «обычный файл» и чтение по одному дескриптору.
            return bytes(self._run(act_names.FS_BINARY_READ_PROTECTED_ACT_NAME, path, FONT_FILE_MAX_BYTES)['data'])
        return bytes(self._run(act_names.FS_BINARY_READ_ACT_NAME, path, offset, size))


def platform_name(ctx):
    """Имя системы атомарным актом `sys.platform` (`Linux`, `Windows`, `Darwin`)."""
    return ctx.kernel_get_act_atomic(act_names.PLATFORM_ACT_NAME).run().value.system


def door(ctx):
    """Дверь либы процесса системы: настройка и платформа (`BaseHost`), файлы — только дверью шрифтов над актами."""
    system = platform_name(ctx)
    windir = ctx.kernel_get_act_atomic(act_names.ENV_GET_ACT_NAME).run(WINDIR_VARIABLE).value
    gate = fontgate.Gate.for_system(system, windir, ActsWorld(ctx))
    return fontgate.MicroimgDoor(gate, BaseHost(fontgate.system_of(system)))

