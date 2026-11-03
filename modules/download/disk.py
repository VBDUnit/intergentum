# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Диск для скачивания в файл: путь — публичной функцией модуля файлов `canonize_path` по обязательной процедуре (060;
модуль файлов — мягкая зависимость: нет его — отказ текстом, путь без канонизации не строится), рабочая папка —
глобальная `{{global.working_dir}}` (её ведёт модуль файлов, арх §14); файл — готовыми актами ядра `fs.*`
(`pitfalls` §0б: модуль файлов их затеняет — лентовые точки и виртуальные тома работают сами).

Запись: с нуля — потоковая тройка `fs.binary.stream_write.*` (она есть и на лентовых точках); докачка — дописывание
`fs.binary.append` (у потоковой записи нет режима дописывания). Обе — через буфер `[file].write_buffer_bytes`: реже
обращения к диску; что не дошло до диска при обрыве, докачается — смещение докачки берётся с диска (арх §7)."""
from kernel.acts import names as act_names
from kernel.modules import FUNCTION_NON_ATOMIC
from kernel.render import RULES_PARAMETERS
from modules.download import state, texts
from modules.download.common import Refusal, act

FILES = 'files'
CANONIZE = 'canonize_path'
WORKING_DIR = 'working_dir'
_ASYNC = act_names.ASYNC_TWIN_SUFFIX
FILE_INFO = act_names.FS_FILE_INFO_ACT_NAME + _ASYNC
FILE_RENAME = act_names.FS_FILE_RENAME_ACT_NAME + _ASYNC
FILE_DELETE = act_names.FS_FILE_DELETE_ACT_NAME + _ASYNC
BINARY_APPEND = act_names.FS_BINARY_APPEND_ACT_NAME + _ASYNC
BINARY_HASH = act_names.FS_BINARY_HASH_ACT_NAME + _ASYNC
WRITE_BEGIN = act_names.FS_BINARY_STREAM_WRITE_BEGIN_ACT_NAME
WRITE_NEXT = act_names.FS_BINARY_STREAM_WRITE_NEXT_ACT_NAME
WRITE_FINISH = act_names.FS_BINARY_STREAM_WRITE_FINISH_ACT_NAME


def _canonize(base, path):
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic(FILES):
        raise Refusal(texts.text('no_files', error='the files module is not loaded'))
    functions = {item.name: item for item in ctx.kernel_get_module_public_functions_atomic(FILES)}
    found = functions.get(CANONIZE)
    if found is None or found.function_class != FUNCTION_NON_ATOMIC:
        raise Refusal(texts.text('no_files', error='the files module has no canonize_path'))
    try:
        return ctx.kernel_call_module_function_non_atomic(FILES, CANONIZE, base, path)
    except (ValueError, OSError) as error:
        raise Refusal(texts.text('bad_path', path=path, error=error)) from None


def working_dir():
    found, value = state.CTX.kernel_global_try_get_atomic(WORKING_DIR)
    if not found or not isinstance(value, str) or not value:
        raise Refusal(texts.text('no_files', error='{{global.working_dir}} is not set'))
    return value


def destination(path):
    """Путь агента (`{{global.*}}` раскрыт; относительный — от рабочей папки) → абсолютный канонический; длиннее
    рамки `[limits].path_max_chars` — отказ."""
    if '{{' in path:
        rendered = state.CTX.kernel_try_render_text_non_atomic(path, options=RULES_PARAMETERS)
        path = rendered if rendered is not None else path
    path = path.strip()
    limit = state.SETTINGS.limits.path_max_chars
    if not path or len(path) > limit:
        raise Refusal(texts.text('path_too_long', limit=limit) if path else texts.text('bad_path', path=path,
                                                                                         error='empty'))
    target = _canonize(working_dir(), path)
    if len(target) > limit:
        raise Refusal(texts.text('path_too_long', limit=limit))
    return target


def inside(folder, name):
    """Имя файла в папке → канонический путь (имя уже очищено `urls.clean_name`)."""
    return destination(folder.rstrip('/\\') + '/' + name)


async def _run(name, *args):
    """Акт `fs.*`: ответ мира (`OSError`) — отказ текстом «диск: …»."""
    try:
        return (await act(name).run_async(*args)).value
    except OSError as error:
        raise Refusal(texts.text('disk', error=error)) from None


async def file_info(path):
    """Сведения о файле (`FileInfo`) или `None` — файла нет."""
    try:
        return (await act(FILE_INFO).run_async(path)).value
    except FileNotFoundError:
        return None
    except OSError as error:
        raise Refusal(texts.text('disk', error=error)) from None


async def size(path):
    """Размер файла в байтах или `None` — файла нет. Это и есть смещение докачки (арх §7: «реальность — факт»)."""
    found = await file_info(path)
    return None if found is None else found.size


async def rename(source, target):
    await _run(FILE_RENAME, source, target)


async def delete(path):
    await _run(FILE_DELETE, path)


async def file_hash(path, algorithm):
    return await _run(BINARY_HASH, path, algorithm)


class Writer:
    """Запись скачанного в `.download`: с нуля (`append=False`, файл создаётся пустым при `open`) или дописыванием
    (`append=True`). Буфер — `[file].write_buffer_bytes`; `close` идемпотентен и сбрасывает остаток."""

    def __init__(self, path, append):
        self.path = path
        self.append = append
        self._buffer = bytearray()
        self._talon = None
        self._limit = state.SETTINGS.file.write_buffer_bytes

    async def open(self):
        if not self.append and self._talon is None:
            self._talon = await _run(WRITE_BEGIN, self.path, True)

    async def write(self, data):
        self._buffer += data
        if len(self._buffer) >= self._limit:
            await self.flush()

    async def flush(self):
        if not self._buffer:
            return
        data = bytes(self._buffer)
        self._buffer.clear()
        if self.append:
            await _run(BINARY_APPEND, self.path, data)
        else:
            await _run(WRITE_NEXT, self._talon, data)

    async def close(self):
        try:
            await self.flush()
        finally:
            talon, self._talon = self._talon, None
            if talon is not None:
                await _run(WRITE_FINISH, talon)
