# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Шрифты ОС для скриптов — дверь шрифтов (`lib/fontgate`; решение владельца 03.11, письмо «дверь шрифтов»).

Скрипты, которые рисуют текст (фасады картинок и документов: `ImageFont.truetype(путь)`), видят шрифты ОС ровно одной
дверью: **чтение && файл шрифта (`.ttf`, `.otf`, `.ttc`, `.otc`) && одна папка системных шрифтов ОС** (Linux —
вглубь `/usr/share/fonts`, путь сверяется после разыменования ссылок; Windows `%WINDIR%\\Fonts` и macOS
`/System/Library/Fonts` — без подкаталогов). Как это ложится на модуль:
- правило доступа прогона — папка шрифтов «только чтение» (`access.rules_for`), рядом с лентовыми точками; объявил
  агент тот же путь сам — его правило остаётся, дубля нет;
- фильтр — в обработчике канала ядра ФС (`channel.serve`): всё, что текстом лежит в папке шрифтов, идёт только через
  дверь (чтение — её проверкой, запись — отказ «доступ запрещён»), и только потом к миру;
- к миру дверь ходит синхронными актами `fs.*` (`ActsWorld`), в потоке слоя `sync` (обработчик канала — корутина);
  цель ссылки — актом `fs.link.read` модуля работы с файлами (у ядра акта нет); модуля нет — ссылка отвергается.

Код мира — свой у модуля (модули самодостаточны, импорт чужого запрещён; библиотека о системе не знает): та же форма у
картинок и у безопасной оболочки."""
from kernel.acts import names as act_names
from kernel.acts.errors import ActNotRegisteredError
from kernel.acts.results import LINK_KIND_DIR, LINK_KIND_FILE, LINK_KIND_OTHER, LINK_KIND_SYMLINK
from modules.typhon_heavy import state
from modules.typhon_heavy.lib import fontgate
from sync.threads import run_blocking

#: Акт модуля работы с файлами «цель символической ссылки» (арх files §10 `fs.link.read`).
LINK_READ_ACT_NAME = 'fs.link.read'
#: Переменная окружения с папкой Windows (папка шрифтов — `%WINDIR%\Fonts`).
WINDIR_VARIABLE = 'WINDIR'
LINK_KINDS = {LINK_KIND_FILE: fontgate.FILE, LINK_KIND_DIR: fontgate.DIR, LINK_KIND_SYMLINK: fontgate.LINK,
              LINK_KIND_OTHER: fontgate.OTHER}
NANOSECONDS = 1_000_000_000


#: Потолок файла шрифта при чтении целиком — со стороны модуля: самые большие системные шрифты (CJK-коллекции .ttc) —
#: десятки мегабайт. Действует меньшее из этого и потолка ядра `fs_read_protected_max_bytes` (умолчание 16 МиБ).
FONT_FILE_MAX_BYTES = 64 * 1024 * 1024


class ActsWorld:
    """Мир двери шрифтов — синхронными актами `fs.*` по имени; путь сюда приходит только после проверки двери."""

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
            return None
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
            # Файл целиком — защищённым чтением ядра (решение владельца 04.11): проверка «обычный файл» и чтение по
            # одному дескриптору, окна для подмены файла на FIFO нет. Куски — обычным чтением окна.
            return bytes(self._run(act_names.FS_BINARY_READ_PROTECTED_ACT_NAME, path, FONT_FILE_MAX_BYTES)['data'])
        return bytes(self._run(act_names.FS_BINARY_READ_ACT_NAME, path, offset, size))


def build(ctx):
    """Дверь шрифтов модуля (`None` — папка шрифтов этой ОС неизвестна): система — атомарным актом `sys.platform`, папка
    Windows — атомарным актом `sys.env.get`."""
    system = ctx.kernel_get_act_atomic(act_names.PLATFORM_ACT_NAME).run().value.system
    windir = ctx.kernel_get_act_atomic(act_names.ENV_GET_ACT_NAME).run(WINDIR_VARIABLE).value
    return fontgate.Gate.for_system(system, windir, ActsWorld(ctx))


def covers(path):
    gate = state.FONTS
    return gate is not None and isinstance(path, str) and gate.covers(path)


async def in_thread(function, *args):
    """Шаг двери (несколько синхронных актов) — в потоке слоя `sync`, не на цикле событий."""
    return await run_blocking(function, *args, sanity=state.alive)


def baseline_read(argument, ctx=None):
    """The read-only system-font branch of path.each_access."""
    from kernel.rules import kit
    gate = state.FONTS
    if isinstance(argument, dict) and gate and gate.covers(argument.get('path')):
        if argument.get('mode') != 'r':
            return kit.fail(ctx, 'Системные шрифты доступны только для чтения. Укажи r.',
                            'System fonts are read-only. Change this paths entry to r.')
        if state.SETTINGS.scripts.auto_system_fonts and gate.permits_declaration(argument['path']):
            return True
    return kit.fail(ctx, 'Это не автоматически разрешённая декларация шрифтов.',
                    'This entry is outside automatic system-font access.')


FONT_ASSERTION = dict(name='typhon_heavy.system_font_read', body=baseline_read, schema=(), sync_allowed=True,
                      description='автоматическое чтение системных шрифтов',
                      prose={'ru': lambda params: 'чтение системных шрифтов включено',
                             'en': lambda params: 'automatic system-font reading is enabled'})
