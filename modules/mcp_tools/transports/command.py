# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Поиск команды сервера на Windows (отчёт М1, «Не сделано»): конфиги MCP запускают серверы как `npx`, `uvx`, `node`,
а на Windows `npx` — это `npx.cmd`. Запуск списком аргументов без оболочки находит только `.exe`, поэтому команду без
пути и без расширения модуль ищет сам — как эталонные клиенты: каталоги `PATH` по порядку, в каждом — расширения
`PATHEXT` по порядку; первое существующее — полный путь. Не нашлось — команда как есть (ОС скажет «не найдено» сама).

Пути — правилами Windows (`ntpath`) независимо от ОС исполнения: так поиск проверяется стендом на любой машине.
Существование файла — функцией вызывающего (актом `fs.file.exists`)."""
import ntpath

#: Расширения по умолчанию, если в окружении нет `PATHEXT` (умолчание Windows).
DEFAULT_PATHEXT = '.COM;.EXE;.BAT;.CMD'


def resolve(command, path, pathext, exists):
    """Команда → полный путь найденного файла или сама команда."""
    if not command or ntpath.dirname(command) or ntpath.splitext(command)[1]:
        return command
    extensions = [ext for ext in (pathext or DEFAULT_PATHEXT).split(';') if ext]
    for folder in (path or '').split(';'):
        folder = folder.strip().strip('"')
        if not folder:
            continue
        for ext in extensions:
            candidate = ntpath.join(folder, command + ext.lower())
            if exists(candidate):
                return candidate
    return command
