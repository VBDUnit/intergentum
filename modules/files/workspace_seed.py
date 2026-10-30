# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Первое наполнение рабочей папки (решение владельца 30.10). Папку по умолчанию `<Документы>/<default_name>` модуль
создаёт и, только если её не было, кладёт в неё стартовые файлы из `data/workspace_seed/` модуля:
1. всё из `root/` — общее для всех языков;
2. поверх — подпапку языка системы (одноимённые файлы заменяются);
3. языка системы нет среди подпапок — язык по умолчанию `[working_dir].seed_default_language`.

Папка уже была — модуль её не трогает: ни новых файлов, ни замены (удалённое человеком не возвращается).
Выключатель — `[working_dir].seed`. Файлы и папки — только актами `fs.*` (затенены этим же модулем — путь проходит
маршрутизатор как у всех); подпапки копируются целиком, в глубину."""
import os

from kernel.acts import names as act_names
from modules.files import state

#: Папка стартовых файлов: путь пакета абсолютный — папку модуля ядро импортирует по абсолютному пути.
SOURCE = os.path.join(os.path.dirname(__file__), 'data', 'workspace_seed')
COMMON = 'root'


def _run(name, *args):
    return state.CTX.kernel_get_act_atomic(name).run(*args).value


def _exists(path):
    return _run(act_names.FS_FILE_EXISTS_ACT_NAME, path)


def ensure(path, language, *, source=SOURCE):
    """Создать рабочую папку → `True`, если папки не было и она наполнена стартовыми файлами."""
    if _exists(path):
        return False
    _run(act_names.FS_DIR_CREATE_ACT_NAME, path, True)
    if not state.SETTINGS.working_dir.seed:
        return False
    languages = {entry.name for entry in _run(act_names.FS_DIR_LIST_ACT_NAME, source)
                 if entry.is_dir and entry.name != COMMON}
    chosen = language if language in languages else state.SETTINGS.working_dir.seed_default_language
    for folder in (COMMON, chosen):
        if folder in languages or folder == COMMON:
            _copy_tree(os.path.join(source, folder), path)
    return True


def _copy_tree(source, target):
    if not _exists(source):
        return
    for entry in _run(act_names.FS_DIR_LIST_ACT_NAME, source):
        origin = os.path.join(source, entry.name)
        destination = os.path.join(target, entry.name)
        if entry.is_dir:
            _run(act_names.FS_DIR_CREATE_ACT_NAME, destination, True)
            _copy_tree(origin, destination)
        else:
            _run(act_names.FS_FILE_WRITE_ACT_NAME, destination, _run(act_names.FS_FILE_READ_ACT_NAME, origin), True)
