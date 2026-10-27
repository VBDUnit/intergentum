# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Свои библиотеки системы против чужих — единственное место признака для оснастки (решение владельца 27.10).

**Своя библиотека** — папка `modules/<модуль>/lib/<имя>/` с паспортом `LIB.toml` (навык modules §3; по паспортам
строится реестр `docs_ru/dev/registries/LIBS.md`). Своё импортировать можно всегда: линтер не считает импорт своей
библиотеки по короткому имени сторонним (файлы служебных подпапок исполняются в чужих процессах, где библиотека лежит в
пути импорта: `.safe_shell/` — `import microimg`, `from safeshell.declaration import …`). Инструмент заголовков лицензии
обходит свои библиотеки и не трогает чужие.

**Чужая библиотека** — всё остальное, кроме стандартной библиотеки и пакетов репозитория. Импорт чужой — нарушение,
если её нет в `ALLOWED_FOREIGN`. Этот перечень пополняется ТОЛЬКО по прямому личному разрешению владельца — с датой и
причиной у строки; сейчас не разрешено ничего.

Оснастка разработки, не система: читает файловую систему напрямую."""
import os

MODULES_DIR = 'modules'
LIB_DIR = 'lib'
LIB_PASSPORT = 'LIB.toml'

#: Чужие библиотеки, которые разрешено импортировать: имя → «дата, кто разрешил, зачем». Только по прямому личному
#: разрешению владельца; сейчас — ничего.
ALLOWED_FOREIGN = {}

_cache = {}


def is_own_library_dir(path):
    """Папка — своя библиотека: в ней лежит паспорт `LIB.toml`."""
    return os.path.isfile(os.path.join(path, LIB_PASSPORT))


def own_libraries(root):
    """Свои библиотеки репозитория с корнем `root` → кортеж `(модуль, имя, папка)` по порядку имён."""
    found = []
    modules = os.path.join(root, MODULES_DIR)
    if not os.path.isdir(modules):
        return ()
    for module in sorted(os.listdir(modules)):
        libs = os.path.join(modules, module, LIB_DIR)
        if not os.path.isdir(libs):
            continue
        for name in sorted(os.listdir(libs)):
            folder = os.path.join(libs, name)
            if os.path.isdir(folder) and is_own_library_dir(folder):
                found.append((module, name, folder))
    return tuple(found)


def own_library_names(root):
    """Имена своих библиотек репозитория (кеш на корень: линтер спрашивает на каждый файл)."""
    key = os.path.realpath(root)
    names = _cache.get(key)
    if names is None:
        names = frozenset(name for _, name, _ in own_libraries(root))
        _cache[key] = names
    return names


def import_allowed(root, name):
    """Можно ли импортировать по короткому имени `name` (корень пакета): своя библиотека или разрешённая чужая."""
    return name in own_library_names(root) or name in ALLOWED_FOREIGN
