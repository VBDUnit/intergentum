# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Встроенные команды SafeShell.

Здесь же — таблица встроенных модулей для реестра: файл, лежащий в этом
каталоге, реестр берёт ОБЫЧНЫМ относительным импортом, а не загрузкой по пути.

⚠ Зачем так, а не через дверь хоста. Встроенные команды импортируют движок
относительно (`..declaration`), а это работает только у модуля, знающего свой
пакет. Загрузка по пути под выдуманным именем пакета не знает. Статический
импорт знает, причём под тем именем, под которым пакет загружен в ЭТОМ процессе
(`modules.safe_shell.lib.safeshell` у хозяина в системе, `safeshell` в рабочем
процессе), и не требует ни динамического импорта, ни файловой системы.

Сравнение путей — строковое (`os.path`), без обращения к диску. Путь, который
строкой не опознан (например, через символическую ссылку), уходит к двери как
обычный файл команды; дверь по умолчанию узнаёт и его.
"""

import os

#: Каталог встроенных команд — строкой, от `__file__` импортированного модуля.
BUILTIN_DIR = os.path.normpath(os.path.dirname(__file__))

#: Имена модулей каталога, которые реестр может взять статическим импортом.
BUILTIN_NAMES = frozenset(
    {"base", "files", "finding", "messages", "patterns", "regex", "services", "text"}
)


def builtin_module_for(path: str):
    """Модуль встроенных команд по пути к его файлу; не встроенный — None.

    ⚠ Импорт — только по прямому совпадению имени из таблицы: ни одно имя не
    берётся из пути, не проверенного таблицей.
    """
    путь = os.path.normpath(str(path))
    # ⚠ normcase: на Windows `c:\…` и `C:\…` - один каталог. Без него встроенный
    # файл, переданный с другим регистром, уходил к двери как чужой.
    if os.path.normcase(os.path.dirname(путь)) != os.path.normcase(BUILTIN_DIR):
        return None
    имя, расширение = os.path.splitext(os.path.basename(путь))
    if расширение != ".py" or имя not in BUILTIN_NAMES:
        return None
    from . import base, files, finding, messages, patterns, regex, services, text

    return {
        "base": base,
        "files": files,
        "finding": finding,
        "messages": messages,
        "patterns": patterns,
        "regex": regex,
        "services": services,
        "text": text,
    }[имя]
