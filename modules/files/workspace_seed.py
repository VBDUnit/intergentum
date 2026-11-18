# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Первое наполнение новой рабочей папки по умолчанию, после загрузки модулей.

Источники — `.workspace_seed` загруженных модулей в порядке загрузки. Языковая папка верхнего уровня
раскрывается в корень рабочей папки только для текущего языка. Она идёт перед общими элементами своего
модуля, чтобы локализованный вариант мог занять имя первым. Уже занятые имена не заменяются."""
import os

from kernel.acts import names as act_names
from kernel.acts.results import LINK_KIND_DIR, LINK_KIND_FILE
from kernel.language import language_code
from kernel.notifications import SEVERITY_WARNING
from modules.files import state, texts
from modules.files.public import binary

FOLDER = '.workspace_seed'
COPY_FAILED = 'files.workspace_seed_copy_failed'


async def _run_async(name, *args):
    return (await state.CTX.kernel_get_act_atomic(act_names.async_twin(name)).run_async(*args)).value


async def _kind(path):
    info = await _run_async(act_names.FS_FILE_LINK_INFO_ACT_NAME, path)
    return info.kind if info is not None else None


def _language(entry):
    if not entry.is_dir or not entry.name.startswith('.'):
        return None
    code = entry.name[1:]
    return code if code.isascii() and language_code(code) == code else None


def _warn(source, target, error):
    state.CTX.kernel_notify_atomic(SEVERITY_WARNING, COPY_FAILED,
                                   {'source': source, 'target': target, 'error': str(error)})


async def _copy_entry_async(source, target, size):
    kind = await _kind(source)
    existing = await _kind(target)
    if kind == LINK_KIND_DIR and existing in (None, LINK_KIND_DIR):
        if existing is None:
            try:
                await _run_async(act_names.FS_DIR_CREATE_ACT_NAME, target, False)
            except FileExistsError:
                if await _kind(target) != LINK_KIND_DIR:
                    return
        await _copy_tree_async(source, target)
    elif kind == LINK_KIND_FILE and existing is None:
        async def read(offset, length):
            return await _run_async(act_names.FS_BINARY_READ_ACT_NAME, source, offset, length)

        if size is None:
            size = (await _run_async(act_names.FS_FILE_INFO_ACT_NAME, source)).size
        try:
            await binary.write_stream(target, read, size, overwrite=False)
        except FileExistsError:
            return


async def _copy_tree_async(source, target, *, language=None):
    entries = sorted(await _run_async(act_names.FS_DIR_LIST_ACT_NAME, source), key=lambda entry: entry.name)
    if language is not None:
        localized = os.path.join(source, '.' + language)
        try:
            if any(_language(entry) == language for entry in entries) and await _kind(localized) == LINK_KIND_DIR:
                await _copy_tree_async(localized, target)
        except OSError as error:
            _warn(localized, target, error)
    for entry in entries:
        if language is not None and _language(entry) is not None:
            continue
        origin, destination = os.path.join(source, entry.name), os.path.join(target, entry.name)
        try:
            await _copy_entry_async(origin, destination, entry.size)
        except OSError as error:
            _warn(origin, destination, error)


async def on_modules_loaded(payload):
    """Папка уже доступна другим модулям. Наполнение — один раз, актами вне замка ядра."""
    target = state.WORKSPACE_SEED.exchange(None)
    if target is None:
        return
    if await _kind(target) != LINK_KIND_DIR:
        return
    language = texts.language()
    for name in payload.modules:
        source = os.path.join(state.CTX.kernel_get_module_info_atomic(name).path, FOLDER)
        try:
            if await _kind(source) == LINK_KIND_DIR:
                await _copy_tree_async(source, target, language=language)
        except OSError as error:
            _warn(source, target, error)
