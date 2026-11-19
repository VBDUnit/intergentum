# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Файлы для тулов модуля: аргумент `path` — взять звук или видео с диска, `dest` — записать результат на диск.

Одна дверь к файлам — модуль файлов (ТЗ `TZ_files_one_door.md` §4, решение владельца 09.11; решение 02.11 «тул в
туле» пересмотрено): чтение — его публичной функцией `read_binary_file_pf_async`, запись — `write_binary_file_pf_async`
(атомарная, недостающие папки создаёт его акт), по обязательной процедуре 060 — модуль загружен, функция есть, класс
функции асинхронный. Исход — значение или исключение, ничего не угадывается по тексту чужого ответа.

Права тул не судит: `path` и `dest` судит распознаватель по праву агента на сам тул этого модуля (ограничение
«где» — `tools/rights_trees/video_audio.py`). Пишет и читает модуль файлов затенёнными актами: лентовые точки,
виртуальные диски и реальный диск — одинаково."""
from kernel.modules.model import FUNCTION_ASYNC
from modules.video_audio import state, texts

FILES = 'files'
READ = 'read_binary_file_pf_async'
WRITE = 'write_binary_file_pf_async'


class FileRefusal(Exception):
    """Файл не прочитан или не записан: текст для агента."""


def _file_refusal(path, error):
    if isinstance(error, FileNotFoundError):
        key = 'file_missing'
    elif isinstance(error, PermissionError):
        key = 'file_denied'
    else:
        key = 'file_access_failed'
    return FileRefusal(texts.text(key, path=path))


async def read(path):
    """Файл → бинарный чанк (публичная функция модуля файлов)."""
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic(FILES):
        raise FileRefusal(texts.text('no_files_door'))
    functions = {item.name: item for item in ctx.kernel_get_module_public_functions_atomic(FILES)}
    found = functions.get(READ)
    if found is None or found.function_class != FUNCTION_ASYNC:
        raise FileRefusal(texts.text('no_files_door'))
    try:
        return await ctx.kernel_call_module_function_async(FILES, READ, path)
    except (OSError, ValueError) as error:          # ответ мира или негодный путь — агенту текстом
        raise _file_refusal(path, error) from None


async def write(chunk, dest):
    """Чанк → файл `dest` (перезапись, атомарно; публичная функция модуля файлов)."""
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic(FILES):
        raise FileRefusal(texts.text('no_files_door'))
    functions = {item.name: item for item in ctx.kernel_get_module_public_functions_atomic(FILES)}
    found = functions.get(WRITE)
    if found is None or found.function_class != FUNCTION_ASYNC:
        raise FileRefusal(texts.text('no_files_door'))
    try:
        await ctx.kernel_call_module_function_async(FILES, WRITE, chunk, dest, True)
    except (OSError, ValueError) as error:
        raise _file_refusal(dest, error) from None
