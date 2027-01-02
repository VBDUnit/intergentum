# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Каталог пакетов (арх II.4.7, II.4.8): фасады из подпапок `.facades` загруженных модулей и доп-каталогов настроек.

**Обходим папки загруженных модулей, а не файловую систему** — пути модулей берутся у менеджера модулей: папка на
диске может принадлежать модулю, который система сознательно не загрузила. Фасады в рабочей папке не ищутся никогда:
фасад — исполняемый код. Перечень файлов подпапки — актом `fs.dir.list`; файлом фасада считается `*.py` без ведущего
подчёркивания (подчёркивание — служебный файл рядом с фасадом).

**Имя и описание пакета узнаются в воркере** (`catalog_async` библиотеки): чтобы их узнать, файл надо исполнить, а
исполнять фасады в процессе системы нельзя. Каталог даёт отображение «имя пакета → путь к файлу» (разворачивание
аргумента `packages`) и материал для описаний.

Сломанный фасад — ERROR `facade_load_failed` с файлом и модулем-владельцем, остальные подключаются; два файла с одним
именем пакета — то же оповещение, в каталог не входит ни один (иначе состав зависел бы от порядка загрузки).

Сверх имени, описания, типов и промпта запись каталога несёт (библиотека 0.7.0, решение архитектора 20.10): `entries` —
точки входа «имя в скрипте → имя типа», которые объявляет сам фасад (по ним тело тула создаёт объекты, не зная
устройства фасада); `groups` — разделы с описаниями; `group_prompts` — промпт раздела (собран в воркере). Фасад без
точек входа загружается, но объектов скрипту не даёт."""
import dataclasses
import os
import re

from kernel.acts import names as act_names
from kernel.modules.model import STATE_LOADED
from kernel.notifications import SEVERITY_ERROR
from modules.typhon_heavy import state
from modules.typhon_heavy.lib import typhon_heavy as lib

#: Служебная подпапка модулей с фасадами — конвенция системы (`060` v26.53-d, арх II.4.7).
FACADES_FOLDER = '.facades'
#: Разделители packages зарезервированы и в имени фасада.
PACKAGE_SEPARATOR = re.compile(r'[,;]')
FACADE_SUFFIX = '.py'
SERVICE_PREFIX = '_'


@dataclasses.dataclass(frozen=True)
class Package:
    name: str
    module: str | None
    path: str
    description: str
    types: tuple
    prompt: str
    entries: tuple          # пары (имя в скрипте, имя типа)
    groups: tuple           # пары (раздел, описание)
    group_prompts: tuple    # пары (раздел, промпт раздела)


@dataclasses.dataclass(frozen=True)
class Catalog:
    packages: tuple         # Package, по имени

    def find(self, name):
        wanted = name.strip().casefold()
        for package in self.packages:
            if package.name.casefold() == wanted:
                return package
        return None

    def names(self):
        return tuple(package.name for package in self.packages)


def _facade_files(folder):
    """Файлы фасадов в папке (нет папки — пусто)."""
    try:
        entries = state.CTX.kernel_get_act_atomic(act_names.FS_DIR_LIST_ACT_NAME).run(folder).value
    except (FileNotFoundError, NotADirectoryError):
        return ()
    return tuple(os.path.join(folder, entry.name) for entry in sorted(entries, key=lambda item: item.name)
                 if entry.is_file and entry.name.endswith(FACADE_SUFFIX) and not entry.name.startswith(SERVICE_PREFIX))


def scan_folders():
    """Папки с фасадами: `(модуль | None, папка, файлы)` — модули в порядке загрузки, затем доп-каталоги настроек."""
    found = []
    for info in state.CTX.kernel_get_modules_atomic(STATE_LOADED):
        folder = os.path.join(info.path, FACADES_FOLDER)
        files = _facade_files(folder)
        if files:
            found.append((info.name, folder, files))
    for folder in state.SETTINGS.facades.extra_dirs:
        files = _facade_files(folder)
        if files:
            found.append((None, folder, files))
    return tuple(found)


def _pairs(value):
    return tuple((str(key), str(item)) for key, item in dict(value or {}).items())


def _failed(module, path, reason):
    state.CTX.kernel_notify_atomic(SEVERITY_ERROR, 'typhon_heavy.facade_load_failed',
                                   {'module': module, 'file': os.path.basename(path), 'reason': reason})


def compose(folders, records):
    """Каталог из папок `scan_folders` и записей каталога библиотеки (путь → запись)."""
    owners = {}
    for module, _folder, files in folders:
        for path in files:
            owners[path] = module
    by_name = {}
    for path, module in owners.items():
        record = records.get(path) or {'error': 'каталог библиотеки не вернул запись'}
        if record.get('error'):
            _failed(module, path, record['error'])
            continue
        if PACKAGE_SEPARATOR.search(record['name']):
            _failed(module, path, f"package name {record['name']!r} contains a reserved separator (comma or semicolon)")
            continue
        package = Package(name=record['name'], module=module, path=path, description=record.get('description', ''),
                          types=tuple(record.get('types', ())), prompt=record.get('prompt', ''),
                          entries=_pairs(record.get('entries')), groups=_pairs(record.get('groups')),
                          group_prompts=_pairs(record.get('group_prompts')))
        by_name.setdefault(package.name.casefold(), []).append(package)
    packages = []
    for same in by_name.values():
        if len(same) > 1:
            for package in same:
                _failed(package.module, package.path, f'имя пакета «{package.name}» объявлено ещё в '
                                                      f'{", ".join(other.path for other in same if other is not package)}')
            continue
        packages.append(same[0])
    return Catalog(tuple(sorted(packages, key=lambda item: item.name.casefold())))


async def rebuild():
    """Пересобрать каталог по загруженным модулям и заменить целиком. Каталоги фасадов объявляются библиотеке до
    сбора (она сама сбрасывает пул — воркеры получают белый список в окружении при запуске)."""
    folders = scan_folders()
    paths = [path for _module, _folder, files in folders for path in files]
    for _module, folder, _files in folders:
        lib.allow_facade_directory(folder)
    records = await lib.catalog_async(paths) if paths else {}
    state.CATALOG = compose(folders, records)
