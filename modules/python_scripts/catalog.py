# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Каталог пакетов (арх II.4): фасады из подпапок `.facades` загруженных модулей и доп-каталогов настроек — те же
пакеты под теми же именами, что у TyphonHeavy (модули независимы: сканирование своё, по той же конвенции).

**Обходим папки загруженных модулей, а не файловую систему** — пути модулей берутся у менеджера модулей (арх II.4.3).
Фасады в рабочей папке не ищутся никогда: фасад — исполняемый код (арх §13 «trust_project_facades намеренно
отсутствует»). Перечень файлов подпапки — актом `fs.dir.list`; файлом фасада считается `*.py` без ведущего
подчёркивания.

**Имя, описание и точки входа узнаются в процессе Python** (рамка `catalog` воркера): чтобы их узнать, файл надо
исполнить, а исполнять фасады в процессе системы нельзя. Сломанный фасад — ERROR `facade_load_failed` с файлом и
модулем-владельцем, остальные подключаются; два файла с одним именем пакета — то же оповещение, в каталог не входит
ни один (иначе состав зависел бы от порядка загрузки).

Собирается задачей по «все модули загружены» (арх §16) и заменяется целиком одним присваиванием."""
import dataclasses
import os
import re

from kernel.acts import names as act_names
from kernel.modules.model import STATE_LOADED
from kernel.notifications import SEVERITY_ERROR
from modules.python_scripts import link as worker_link, state

#: Служебная подпапка модулей с фасадами — конвенция системы (`060` v26.53-d).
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
    entries: tuple          # имена точек входа в скрипте
    types: tuple
    groups: tuple           # пары (раздел, описание)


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


def failed(module, path, reason):
    state.CTX.kernel_notify_atomic(SEVERITY_ERROR, 'python_scripts.facade_load_failed',
                                   {'module': module, 'file': os.path.basename(path), 'reason': reason})


def compose(folders, records):
    """Каталог из папок `scan_folders` и записей процесса Python (путь → запись)."""
    by_name = {}
    for module, _folder, files in folders:
        for path in files:
            record = records.get(path) or {'error': 'the Python process returned no record'}
            if record.get('error'):
                failed(module, path, record['error'])
                continue
            if PACKAGE_SEPARATOR.search(record['name']):
                failed(module, path, f"package name {record['name']!r} contains a reserved separator (comma or semicolon)")
                continue
            package = Package(name=record['name'], module=module, path=path,
                              description=record.get('description', ''), entries=tuple(record.get('entries', ())),
                              types=tuple(record.get('types', ())),
                              groups=tuple(tuple(pair) for pair in record.get('groups', ())))
            by_name.setdefault(package.name.casefold(), []).append(package)
    packages = []
    for same in by_name.values():
        if len(same) > 1:
            for package in same:
                failed(package.module, package.path, f'имя пакета «{package.name}» объявлено ещё в '
                                                     f'{", ".join(other.path for other in same if other is not package)}')
            continue
        packages.append(same[0])
    return Catalog(tuple(sorted(packages, key=lambda item: item.name.casefold())))


async def _describe(paths):
    """Записи фасадов из процесса Python (рамка `catalog`); вывод, напечатанный фасадами при загрузке, не нужен."""
    runtime = state.RUNTIME
    worker = worker_link.WorkerLink(state.CTX)
    if not await worker.start(runtime.argv(state.SETTINGS.runtime.unbuffered), None):
        return {path: {'error': f'the Python process did not start: {worker.launch_error}'} for path in paths}
    try:
        await worker.send(('catalog', {'paths': list(paths)}))
        while True:
            frame = await worker.receive()
            if frame is None:
                reason = worker.diagnostics.strip() or 'the Python process ended without an answer'
                return {path: {'error': reason} for path in paths}
            if frame[0] == 'catalog':
                await worker.reap()
                return frame[1]
    finally:
        await worker.terminate()


async def rebuild():
    """Пересобрать каталог по загруженным модулям и заменить целиком."""
    folders = scan_folders()
    paths = [path for _module, _folder, files in folders for path in files]
    records = await _describe(paths) if paths else {}
    state.CATALOG = compose(folders, records)
