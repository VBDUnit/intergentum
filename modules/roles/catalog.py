# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Поиск ролей (ТЗ 2.5 §2.5; арх модуля, справочный блок «Список ролей — прямое чтение с диска, без кеша»).

Истина о ролях — файлы: каждый вызов читает диск заново, без кеша и слежения. Папки — `.roles` в папке каждого
загруженного модуля (в порядке загрузки) и, только при включённой настройке `[scan].include_working_dir` и просьбе
вызывающего, `.roles` в рабочей папке системы (глобальная `working_dir`). Файлы — `.md`, в имени по алфавиту.

Коллизии имён (без учёта регистра): модуль сильнее рабочей папки — роль рабочей папки недоступна (подсунуть файл в
рабочую папку — не способ подменить стоковую роль); два модуля — ни одна не берётся по голому имени, обе адресуются
`модуль:имя`. Битый файл пропускается с WARNING `roles.role_file_invalid`, дубль имени в одной папке — второй по алфавиту
пропускается с WARNING `roles.duplicate_role_name`; оба — один раз на пару «путь, время изменения».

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
QUALIFIER = ':'
INVALID = 'roles.role_file_invalid'
DUPLICATE = 'roles.duplicate_role_name'

_LIST, _READ, _INFO = act_names.FS_DIR_LIST_ACT_NAME, act_names.FS_FILE_READ_ACT_NAME, act_names.FS_FILE_INFO_ACT_NAME


@dataclasses.dataclass(frozen=True)
class RoleEntry:
    """Найденная роль: имя из шапки, адрес (голое имя или `источник:имя` при коллизии), источник — имя модуля или
    `WORKING_DIR`, абсолютный путь, названия и описание словарями языков."""
    name: str
    address: str
    source: str
    path: str
    titles: dict
    description: dict


class Catalog:
    """Роли одного поиска — неизменяемый снимок на момент чтения диска."""

    __slots__ = ('roles', '_bare', '_qualified', '_ambiguous')

    def __init__(self, roles, ambiguous):
        self.roles = roles
        self._bare = {names.key(entry.name): entry for entry in roles if entry.address == entry.name}
        self._qualified = {(entry.source, names.key(entry.name)): entry for entry in roles}
        self._ambiguous = ambiguous

    def find(self, address):
        """Роль по адресу — имени без учёта регистра или `источник:имя`; нет или имя неоднозначно — `None`."""
        if not isinstance(address, str):
            return None
        source, separator, name = address.partition(QUALIFIER)
        if separator:
            name = name.strip()
            return self._qualified.get((source.strip(), names.key(name))) if names.is_valid(name) else None
        return self._bare.get(names.key(address)) if names.is_valid(address) else None

    def ambiguous(self, name):
        """Адреса ролей, которые делят это имя (коллизия двух модулей); нет коллизии — пустой кортеж."""
        return self._ambiguous.get(names.key(name), ()) if names.is_valid(name) else ()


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
    """Два файла одной папки называют одну роль: взят первый по алфавиту, второй пропущен (вердикт архитектора 22.10)
    — оператору дубль словами и обоими путями, один раз на пару «путь, время изменения»."""
    if state.WARNED.try_add((path, stamp), True):
        text = (f'дубль роли {name}: файлы {kept} и {path} в одной папке называют одну и ту же роль (имя без учёта '
                f'регистра); взят {kept} — первый по алфавиту, {path} пропущен. Удалите дубль или дайте ему другое имя '
                f'в шапке (name)')
        ctx.kernel_notify_atomic(SEVERITY_WARNING, DUPLICATE, {'text': text, 'name': name, 'kept': kept,
                                                               'skipped': path})


def _walk(ctx, folders):
    """Обход: отдаёт запросы `(акт, путь)`, получает их значения (или исключение «нет такого»); итог — роли по
    источникам в порядке папок."""
    found = []
    for source, folder in folders:
        try:
            entries = yield _LIST, folder
        except (FileNotFoundError, NotADirectoryError):
            continue
        seen = {}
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
    by_name = {}
    for source, role, path in found:
        by_name.setdefault(names.key(role.name), []).append((source, role, path))
    roles, ambiguous = [], {}
    for key, group in by_name.items():
        modules = [item for item in group if item[0] != WORKING_DIR]
        if modules:
            group = modules                              # модуль сильнее рабочей папки
        qualify = len(group) > 1
        addresses = []
        for source, role, path in group:
            address = f'{source}{QUALIFIER}{role.name}' if qualify else role.name
            addresses.append(address)
            roles.append(RoleEntry(role.name, address, source, path, role.titles, role.description))
        if qualify:
            ambiguous[key] = tuple(addresses)
    return Catalog(tuple(roles), ambiguous)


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
