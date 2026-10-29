# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Поиск ролей (ТЗ 2.5 §2.5; арх модуля, справочный блок «Список ролей — прямое чтение с диска, без кеша»).

Истина о ролях — файлы: каждый вызов читает диск заново, без кеша и слежения. Папки — `.roles` в папке каждого
загруженного модуля (в порядке загрузки) и, только при включённой настройке `[scan].include_working_dir` и просьбе
вызывающего, `.roles` в рабочей папке системы (глобальная `working_dir`). Файлы — `.md`, в имени по алфавиту.

Имя роли однозначно (без учёта регистра; решение владельца 29.10): из двух ролей с одним именем берётся найденная раньше
— папки идут в порядке загрузки модулей, рабочая папка последней (подсунуть файл в рабочую папку — не способ подменить
стоковую роль), в папке — файлы по алфавиту; вторая не загружается, WARNING `roles.duplicate_role_name` с обоими путями.
Адресов вида `модуль:имя` нет. Битый файл пропускается с WARNING `roles.role_file_invalid`; оба предупреждения — один раз
на пару «путь, время изменения».

Обход написан один раз — генератором запросов к файловой системе; синхронный поиск (функции без замка) и асинхронный
(тела тулов, задачи) — два исполнителя одного обхода актами `fs.*` и их асинхронными двойниками."""
import dataclasses
import os

from kernel.acts import names as act_names
from kernel.notifications import SEVERITY_WARNING
from modules.roles import names, rolefile, state

FOLDER = '.roles'
SUFFIX = '.md'
WORKING_DIR = 'Working dir'
WORKING_DIR_GLOBAL = 'working_dir'
INVALID = 'roles.role_file_invalid'
DUPLICATE = 'roles.duplicate_role_name'

_LIST, _READ, _INFO = act_names.FS_DIR_LIST_ACT_NAME, act_names.FS_FILE_READ_ACT_NAME, act_names.FS_FILE_INFO_ACT_NAME


@dataclasses.dataclass(frozen=True)
class RoleEntry:
    """Найденная роль: имя из шапки, адрес (то же имя — имя однозначно), источник — имя модуля или `WORKING_DIR`,
    абсолютный путь, названия и описание словарями языков."""
    name: str
    address: str
    source: str
    path: str
    titles: dict
    description: dict


class Catalog:
    """Роли одного поиска — неизменяемый снимок на момент чтения диска."""

    __slots__ = ('roles', '_by_name')

    def __init__(self, roles):
        self.roles = roles
        self._by_name = {names.key(entry.name): entry for entry in roles}

    def find(self, name):
        """Роль по имени без учёта регистра; нет — `None`."""
        if not isinstance(name, str) or not names.is_valid(name):
            return None
        return self._by_name.get(names.key(name))


def _folders(ctx, include_working_dir):
    folders = [(module, os.path.join(ctx.kernel_get_module_info_atomic(module).path, FOLDER))
               for module in ctx.kernel_get_module_names_atomic()]
    if include_working_dir and state.SETTINGS.scan.include_working_dir:
        found, value = ctx.kernel_global_try_get_atomic(WORKING_DIR_GLOBAL)
        if found and isinstance(value, str) and value:
            folders.append((WORKING_DIR, os.path.join(value, FOLDER)))
    return folders


def _warn(ctx, path, stamp, reason):
    if state.WARNED.try_add((path, stamp), True):
        ctx.kernel_notify_atomic(SEVERITY_WARNING, INVALID, f'файл роли {path} пропущен: {reason}')


def _warn_duplicate(ctx, name, kept, path, stamp):
    """Два файла называют одну роль: взят найденный раньше, второй пропущен (вердикт архитектора 22.10, решение
    владельца 29.10) — оператору дубль словами и обоими путями, один раз на пару «путь, время изменения»."""
    if state.WARNED.try_add((path, stamp), True):
        text = (f'дубль роли {name}: файлы {kept} и {path} называют одну и ту же роль (имя без учёта регистра); взят '
                f'{kept} — найден раньше (модуль раньше в порядке загрузки, рабочая папка последней, в папке — по '
                f'алфавиту), {path} не загружен. Удалите дубль или дайте ему другое имя в шапке (name)')
        ctx.kernel_notify_atomic(SEVERITY_WARNING, DUPLICATE, {'text': text, 'name': name, 'kept': kept,
                                                               'skipped': path})


def _walk(ctx, folders):
    """Обход: отдаёт запросы `(акт, путь)`, получает их значения (или исключение «нет такого»); итог — роли по
    источникам в порядке папок."""
    found = []
    seen = {}
    for source, folder in folders:
        try:
            entries = yield _LIST, folder
        except (FileNotFoundError, NotADirectoryError):
            continue
        for entry in sorted(entries, key=lambda item: item.name):
            if not entry.is_file or not entry.name.endswith(SUFFIX):
                continue
            path = os.path.join(folder, entry.name)
            try:
                stamp = (yield _INFO, path).modified
                text = (yield _READ, path).decode('utf-8')
            except FileNotFoundError:
                continue                                 # файл исчез между перечнем и чтением: его нет
            except UnicodeDecodeError:
                _warn(ctx, path, stamp, 'не текст UTF-8')
                continue
            try:
                role = rolefile.parse(ctx, text)
            except rolefile.RoleFileError as error:
                _warn(ctx, path, stamp, str(error))
                continue
            key = names.key(role.name)
            if key in seen:
                _warn_duplicate(ctx, role.name, seen[key], path, stamp)
                continue
            seen[key] = path
            found.append((source, role, path))
    return found


def _catalog(found):
    return Catalog(tuple(RoleEntry(role.name, role.name, source, path, role.titles, role.description)
                         for source, role, path in found))


def scan(ctx, include_working_dir):
    """Поиск ролей синхронными актами (вне замка ядра) → `Catalog`."""
    walk = _walk(ctx, _folders(ctx, include_working_dir))
    reply = None
    error = None
    while True:
        try:
            act, path = walk.throw(error) if error is not None else walk.send(reply)
        except StopIteration as stop:
            return _catalog(stop.value)
        reply = error = None
        try:
            reply = ctx.kernel_get_act_atomic(act).run(path).value
        except (FileNotFoundError, NotADirectoryError) as missing:
            error = missing


async def scan_async(ctx, include_working_dir):
    """Поиск ролей асинхронными двойниками актов → `Catalog`."""
    walk = _walk(ctx, _folders(ctx, include_working_dir))
    reply = None
    error = None
    while True:
        try:
            act, path = walk.throw(error) if error is not None else walk.send(reply)
        except StopIteration as stop:
            return _catalog(stop.value)
        reply = error = None
        try:
            reply = (await ctx.kernel_get_act_atomic(act_names.async_twin(act)).run_async(path)).value
        except (FileNotFoundError, NotADirectoryError) as missing:
            error = missing
