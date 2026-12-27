# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обработчик канала ядра файловой системы песочницы (арх II.6.6, II.6.7, II.8.1) — в процессе системы.

Ядро в воркере (`external_environment/chunk_core.py`) своих данных не имеет и спрашивает нас посреди работы скрипта;
библиотека — курьер: доставляет байты запроса и возвращает байты ответа. Формат — договор ядра и обработчика:
базовый слой сериализации системы (078), запрос `(операция, аргументы…)`, ответ `('ok', значение)` либо
`('error', номер ошибки ОС, текст)`.

**Здесь — только обращение наружу, файловыми актами по имени** (асинхронные двойники `fs.*`): кто их завёл — ядро или
модуль работы с файлами, затеняющий их ради лентовых точек `/mnt/*` и виртуальных дисков, — обработчику знать не надо
(арх II.7.2). Обработчик исполняется в контексте тела тула (библиотека зовёт его изнутри ожидания результата), поэтому
затенённый акт знает, чья это лента. Ответ ОС (`OSError` и наследники) уезжает в воркер номером и текстом, и ядро
поднимает тот же класс; прочее — поломка, пусть летит (библиотека превратит её в отказ канала, ядро — в доклад).

**Папка шрифтов ОС** (решение владельца 03.11, `fonts`): всё, что текстом лежит в ней, идёт только через дверь шрифтов
— сначала её проверка (файл шрифта, без подкаталогов на Windows и macOS, ссылки — после разыменования), потом мир;
запись — отказ «доступ запрещён». Слою правил дверь показывает разыменованный вид: допущенный файл — обычный файл
(ссылки внутри папки слой иначе отверг бы), недопущенное — «нет такого файла».

**Ссылки.** Слою правил библиотеки нужен `lstat` — сведения без разыменования ссылки (арх II.6.5 «Ссылки проверяет
слой»): базовый акт ядра `fs.file.link_info` (письмо №7, вердикт архитектора 20.10; модуль файлов его затеняет). Имя
не видно ему, но видно `fs.file.info` — виртуальная точка, ссылок там нет по построению."""
import asyncio
import errno

from kernel.acts import names as act_names
from kernel.acts.errors import (ActBlockedError, ActNotAllowedError, ActNotRegisteredError, ActRefusedError,
                                ActVetoedError)
from kernel.serialization import kernel_deserialize_value_non_atomic, kernel_serialize_value_non_atomic
from modules.typhon_heavy import fonts, state

#: Вид имени без разыменования, при котором слою правил нужна только пометка «ссылка» (акт ядра `fs.file.link_info`).
LINK_KIND = 'link'
#: Номер ошибки ОС «доступ запрещён» (POSIX `EACCES`): отказ акта по смыслу аргументов уезжает скрипту так.
EACCES = 13
#: Текст отказа ОС «доступ запрещён» — его и видит скрипт при отказе акта по смыслу аргументов. Текст отказа ядра
#: (имя акта, служебная формулировка) в скрипт не уходит: агенту — ответ, как от обычной ФС (вердикт 22.10).
PERMISSION_DENIED = 'Permission denied'


#: Стандартные тексты ошибок ОС по имени кода (POSIX): их и видит скрипт. Служебный текст акта (имя акта, своя
#: формулировка) в скрипт не уходит — агенту ответ, как от обычной файловой системы (вердикт 22.10). Таблица своя, а не
#: `os.strerror`: тот читает локаль процесса, а это внешняя среда; номер берётся у `errno` — имена кодов одни на ОС.
STANDARD_TEXTS = {'ENOENT': 'No such file or directory', 'EACCES': 'Permission denied',
                  'EPERM': 'Operation not permitted', 'EEXIST': 'File exists', 'ENOTDIR': 'Not a directory',
                  'EISDIR': 'Is a directory', 'EINVAL': 'Invalid argument', 'ENOTEMPTY': 'Directory not empty',
                  'ENOSPC': 'No space left on device', 'EROFS': 'Read-only file system',
                  'ENAMETOOLONG': 'File name too long', 'EBADF': 'Bad file descriptor', 'EXDEV': 'Invalid cross-device link',
                  'EBUSY': 'Device or resource busy', 'EIO': 'Input/output error'}
#: Текст для кода вне таблицы — общий ответ ОС «ошибка ввода-вывода».
FALLBACK_TEXT = STANDARD_TEXTS['EIO']
#: Акты ФС при добавлении диагностического текста могут сохранить класс исключения без числового errno.
ERROR_TYPES = ((FileNotFoundError, errno.ENOENT), (FileExistsError, errno.EEXIST),
               (IsADirectoryError, errno.EISDIR), (NotADirectoryError, errno.ENOTDIR),
               (PermissionError, errno.EACCES))


def _standard_text(number):
    return STANDARD_TEXTS.get(errno.errorcode.get(number, ''), FALLBACK_TEXT)


def _error_number(error):
    if error.errno:
        return error.errno
    return next((number for kind, number in ERROR_TYPES if isinstance(error, kind)), None)


def _act(name):
    return state.CTX.kernel_get_act_atomic(name)


async def _run(name, *args):
    return (await _act(act_names.async_twin(name)).run_async(*args)).value


def _stat_record(info, nlink):
    kind = 'dir' if info.is_dir else ('file' if info.is_file else 'other')
    return {'size': info.size, 'kind': kind, 'mtime': info.modified.timestamp(), 'atime': None,
            'btime': None, 'metatime': None, 'nlink': nlink}


async def _stat(path):
    try:
        info = await _run(act_names.FS_FILE_INFO_ACT_NAME, path)
    except FileNotFoundError:
        return None
    return _stat_record(info, 1 if info.is_file else None)


async def _lstat(path):
    found = await _run(act_names.FS_FILE_LINK_INFO_ACT_NAME, path)
    if found is None:
        return await _stat(path)
    if found.kind == LINK_KIND:
        return {'size': 0, 'kind': 'link', 'mtime': None, 'atime': None, 'btime': None, 'metatime': None,
                'nlink': found.links}
    record = await _stat(path)
    if record is not None:
        record['nlink'] = found.links
    return record


async def _list(path):
    return [entry.name for entry in await _run(act_names.FS_DIR_LIST_ACT_NAME, path)]


async def _config():
    mounts = state.SETTINGS.mounts
    return {'window': mounts.read_window_bytes, 'inline': mounts.inline_threshold_bytes}


async def _read(path, offset, size):
    return await _run(act_names.FS_BINARY_READ_ACT_NAME, path, offset, size)


async def _write(path, data):
    await _run(act_names.FS_FILE_WRITE_ACT_NAME, path, data)


async def _append(path, data):
    await _run(act_names.FS_FILE_APPEND_ACT_NAME, path, data)


async def _mkdir(path):
    await _run(act_names.FS_DIR_CREATE_ACT_NAME, path, False)


async def _rmdir(path):
    await _run(act_names.FS_DIR_DELETE_ACT_NAME, path, False)


async def _unlink(path):
    await _run(act_names.FS_FILE_DELETE_ACT_NAME, path)


async def _rename(source, target):
    await _run(act_names.FS_FILE_RENAME_ACT_NAME, source, target)


def _link_target(path):
    """Цель символической ссылки, как она записана, — актом `fs.link.read` модуля работы с файлами (арх files §10; у ядра
    цели нет). Модуля нет или имя не ссылка — `OSError`: слой правил такую ссылку отвергает."""
    try:
        act = _act(fonts.LINK_READ_ACT_NAME)
    except ActNotRegisteredError:
        raise OSError(errno.ENOSYS, 'symbolic link targets cannot be read here', path) from None
    target = act.run(path).value
    if target is None:
        raise OSError(errno.EINVAL, STANDARD_TEXTS['EINVAL'], path)
    return target


async def _readlink(path):
    """Нужна слою правил при режиме ссылок `deny_except` (решение владельца 12.11): по ссылке в папке-исключении идут и
    пускают, только если цель разрешена. Акт синхронный — шагом в потоке слоя `sync`, не на цикле событий."""
    return await fonts.in_thread(_link_target, path)


async def _publish_begin(path):
    return (await _act(act_names.FS_BINARY_STREAM_WRITE_BEGIN_ACT_NAME).run_async(path, False)).value


async def _publish_next(talon, data):
    await _act(act_names.FS_BINARY_STREAM_WRITE_NEXT_ACT_NAME).run_async(talon, data)


async def _publish_finish(talon):
    await _act(act_names.FS_BINARY_STREAM_WRITE_FINISH_ACT_NAME).run_async(talon)


OPERATIONS = {'publish_begin': _publish_begin, 'publish_next': _publish_next,
              'publish_finish': _publish_finish, 'config': _config, 'stat': _stat, 'lstat': _lstat, 'list': _list, 'read': _read, 'write': _write,
              'append': _append, 'mkdir': _mkdir, 'rmdir': _rmdir, 'unlink': _unlink, 'rename': _rename,
              'readlink': _readlink}


# --- папка шрифтов ОС: только дверью шрифтов ---

def _font_info(path):
    """Сведения имени в папке шрифтов, как их видит дверь: допущенный файл шрифта или папка — запись `stat`; иначе
    `None` (для скрипта такого имени нет)."""
    gate = state.FONTS
    try:
        size, mtime_ns = gate.stat(path)
        return {'size': size, 'kind': 'file', 'mtime': mtime_ns / fonts.NANOSECONDS, 'atime': None, 'btime': None,
                'metatime': None, 'nlink': gate.names(path)}   # настоящее число имён: файл с несколькими — отказ слоя
    except OSError:
        pass
    try:
        mtime_ns = gate.dir_mtime(path)
    except OSError:
        return None
    return {'size': 0, 'kind': 'dir', 'mtime': mtime_ns / fonts.NANOSECONDS, 'atime': None, 'btime': None,
            'metatime': None, 'nlink': None}


def _font_list(path):
    return [name for name, _kind, _real in state.FONTS.list_dir(path)]


def _font_read(path, offset, size):
    return state.FONTS.read(path, offset, size)


def _font_readlink(path):
    """В папке шрифтов ссылок для скрипта нет: дверь показывает разыменованный вид."""
    raise OSError(errno.EINVAL, STANDARD_TEXTS['EINVAL'], path)


#: Операции чтения над папкой шрифтов — дверью (синхронные шаги, в потоке слоя `sync`); `lstat` — как `stat`:
#: дверь отдаёт разыменованный вид.
FONT_READS = {'stat': _font_info, 'lstat': _font_info, 'list': _font_list, 'read': _font_read,
              'readlink': _font_readlink}
#: Операции записи и их пути (номера аргументов): путь в папке шрифтов — отказ.
WRITES = {'publish_begin': (0,), 'write': (0,), 'append': (0,), 'mkdir': (0,), 'rmdir': (0,), 'unlink': (0,), 'rename': (0, 1)}

#: Запись в ленту становится видимой на publish_finish. Начало и порции потока идут во временное хранилище Files.
MUTATIONS = frozenset(('write', 'append', 'mkdir', 'rmdir', 'unlink', 'rename', 'publish_finish'))
#: Отказы проверки пути, доступа и предусловий операции. Остальные ошибки ввода-вывода могут прийти после изменения.
BEFORE_MUTATION = frozenset((errno.ENOENT, errno.ENOTDIR, errno.EISDIR, errno.EEXIST, errno.ENOTEMPTY, errno.EACCES,
                             errno.EPERM, errno.EROFS, errno.ENAMETOOLONG, errno.EXDEV))


class FileEffects:
    def __init__(self):
        self.possible = False


async def _perform(operation, args, effects):
    """Операция канала: в папке шрифтов — только дверью шрифтов; остальное — файловыми актами как прежде."""
    if operation in FONT_READS and args and fonts.covers(args[0]):
        return await fonts.in_thread(FONT_READS[operation], *args)
    for index in WRITES.get(operation, ()):
        if index < len(args) and fonts.covers(args[index]):
            state.FONTS.refuse_write(args[index])
    perform = OPERATIONS[operation]
    if effects is None or operation not in MUTATIONS:
        return await perform(*args)
    try:
        value = await perform(*args)
    except (ActBlockedError, ActNotAllowedError, ActNotRegisteredError, ActRefusedError):
        raise
    except ActVetoedError as error:
        if error.phase == 'после':
            effects.possible = True
        raise
    except OSError as error:
        if _error_number(error) not in BEFORE_MUTATION:
            effects.possible = True
        raise
    except (asyncio.CancelledError, Exception):
        # Поток ОС мог успеть произвести изменение, пока тело теряло ответ.
        effects.possible = True
        raise
    effects.possible = True
    return value


async def serve(request, effects=None, output=None):
    """Обработчик запроса ядра (`on_core_request` библиотеки): байты запроса → байты ответа."""
    operation, *args = kernel_deserialize_value_non_atomic(request)
    try:
        if operation == 'output':
            if output is None:
                raise PermissionError(EACCES, PERMISSION_DENIED)
            value = output.receive(*args)
        else:
            value = await _perform(operation, args, effects)
    except OSError as error:
        number = _error_number(error) or EACCES
        answer = ('error', number, _standard_text(number))
    except ActRefusedError:
        answer = ('error', EACCES, PERMISSION_DENIED)
    else:
        answer = ('ok', value)
    return kernel_serialize_value_non_atomic(answer)
