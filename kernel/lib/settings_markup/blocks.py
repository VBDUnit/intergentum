# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Блоки разметки `#@` и к чему они относятся (канон: `appendix_gui_settings_markup.md` §2).

- Блок — строки `#@` подряд; обычный комментарий `#` между ними и до цели блок не рвёт, **пустая строка — рвёт**.
- Блок относится к ближайшей следующей строке-не-комментарию: ключу или заголовку секции.
- **Шапка** — первый блок файла, отделённый пустой строкой (до неё в файле нет ни ключей, ни секций).
- **Блок «про запас»** — отделённый пустой строкой блок с `key = "путь"`: разметка для ключа, которого в файле нет.
- Тело блока — TOML (`tomllib`); ошибка в нём форму не роняет: у блока `error`, данных нет.

Блок, оторванный пустой строкой, без `key` и не шапка, — `orphan`: разметка ни к чему не относится (видна ошибкой).

Копия либы модуля gui `modules/gui/lib/markup` (ядро от модулей не зависит; ТЗ `TZ_kernel_protected_settings`
§2.8): правка одной — сверить с другой."""
import dataclasses
import tomllib

__all__ = ('Block', 'blocks')

HEADER = 'header'
KEY = 'key'
SECTION = 'section'
SPARE = 'spare'
ORPHAN = 'orphan'


@dataclasses.dataclass(frozen=True)
class Block:
    #: `header` / `key` / `section` / `spare` / `orphan`.
    kind: str
    #: Путь цели (у шапки и сироты — пустой; у блока «про запас» — из `key`).
    path: tuple
    data: dict
    error: str | None
    #: Номер первой строки блока (с нуля).
    line: int


def _parse(lines):
    try:
        return tomllib.loads('\n'.join(lines)), None
    except tomllib.TOMLDecodeError as error:
        return {}, str(error)


def _spare_path(data):
    key = data.get('key')
    if isinstance(key, str) and key:
        return tuple(key.split('.'))
    return None


def blocks(result):
    """`Scan` → блоки по порядку строк."""
    out = []
    pending = []                                      # строки текущего блока
    first_line = None
    detached = False                                  # между блоком и целью была пустая строка
    seen_target = False
    last = max([*result.markup, *result.targets, *result.blanks, *result.comments, -1])

    def close(kind, path):
        nonlocal pending, first_line, detached
        data, error = _parse(pending)
        out.append(Block(kind, path, data, error, first_line))
        pending, first_line, detached = [], None, False

    def close_detached():
        data, _ = _parse(pending)
        spare = _spare_path(data)
        if not seen_target and not out:
            close(HEADER, ())
        elif spare is not None:
            close(SPARE, spare)
        else:
            close(ORPHAN, ())

    for line in range(last + 1):
        if line in result.markup:
            if pending and detached:
                close_detached()                      # новый блок после пустой строки — прежний оторван
            if not pending:
                first_line = line
            pending.append(result.markup[line])
        elif line in result.blanks:
            if pending:
                detached = True
        elif line in result.targets:
            target = result.targets[line]
            if pending:
                if detached:
                    close_detached()
                else:
                    close(KEY if target.kind == KEY else SECTION, target.path)
            seen_target = True
    if pending:
        close_detached()
    return out
