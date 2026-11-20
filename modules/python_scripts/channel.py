# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обработчик запросов `sfs` скрипта (арх II.6.1–II.6.3) — в процессе системы.

Ядро ФС в процессе скрипта (`external_environment/stdio_core.py`) своих данных не имеет и спрашивает нас посреди
работы скрипта рамкой `('ask', запрос)`; ответ уходит рамкой `('reply', ответ)`. Запрос — `(операция, аргументы…)`,
ответ — `('ok', значение)` либо `('error', номер ошибки ОС, текст)`. Тот же договор, что у обработчика канала
TyphonHeavy (`modules/typhon_heavy/channel.py`); модули независимы, код скопирован (арх §3).

**Здесь — только обращение наружу, файловыми актами по имени** (асинхронные двойники `fs.*`): кто их завёл — ядро или
модуль работы с файлами, затеняющий их ради лентовых точек `/mnt/*` и виртуальных дисков, — обработчику знать не
надо. Обработчик исполняется в контексте тела тула (тело само читает рамки процесса), поэтому затенённый акт знает,
чья это лента. Ответ ОС (`OSError` и наследники) уезжает в процесс номером и стандартным текстом ОС по номеру (`STANDARD_TEXTS`: служебный текст акта скрипту не показывается, вердикт 22.10), и ядро там поднимает тот же
класс; отказ акта по смыслу аргументов — «доступ запрещён»; прочее — поломка, пусть летит.

**Входные данные — из недоверенного процесса** (арх II.6.3 «Чего фронтенду всё равно нельзя»): неизвестная операция,
не та арность, не те типы, отрицательное смещение — ответ «неверный аргумент», а не падение нашего процесса.

**Ссылки.** Слою правил нужен `lstat` — сведения без разыменования ссылки: базовый акт ядра `fs.file.link_info`."""
import errno

from kernel.acts import names as act_names
from kernel.acts.errors import ActNotRegisteredError, ActRefusedError
from modules.python_scripts import state
from sync.threads import run_blocking

#: Вид имени без разыменования, при котором слою правил нужна только пометка «ссылка» (акт ядра `fs.file.link_info`).
LINK_KIND = 'link'
#: Номер ошибки ОС «доступ запрещён» (POSIX `EACCES`): отказ акта по смыслу аргументов уезжает скрипту так.
EACCES = 13
#: Текст отказа ОС «доступ запрещён» — его и видит скрипт при отказе акта по смыслу аргументов. Текст отказа ядра
#: (имя акта, служебная формулировка) в скрипт не уходит: агенту — ответ, как от обычной ФС (вердикт 22.10).
PERMISSION_DENIED = 'Permission denied'
#: Номер ошибки ОС «неверный аргумент» (POSIX `EINVAL`): кривой запрос недоверенного процесса.
EINVAL = 22
#: «Функция не реализована» (POSIX `ENOSYS`): цель ссылки прочитать нечем — модуля работы с файлами нет.
ENOSYS = errno.ENOSYS
#: Акт модуля работы с файлами «цель символической ссылки» (арх files §10 `fs.link.read`).
LINK_READ_ACT_NAME = 'fs.link.read'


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


def _standard_text(number):
    return STANDARD_TEXTS.get(errno.errorcode.get(number, ''), FALLBACK_TEXT)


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
        act = _act(LINK_READ_ACT_NAME)
    except ActNotRegisteredError:
        raise OSError(ENOSYS, 'symbolic link targets cannot be read here', path) from None
    target = act.run(path).value
    if target is None:
        raise OSError(EINVAL, _standard_text(EINVAL), path)
    return target


async def _readlink(path):
    """Нужна слою правил при режиме ссылок `deny_except` (решение владельца 12.11): по ссылке в папке-исключении идут и
    пускают, только если цель разрешена. Акт синхронный — шагом в потоке слоя `sync`, не на цикле событий."""
    return await run_blocking(_link_target, path, sanity=state.alive)


async def _publish_begin(path):
    return (await _act(act_names.FS_BINARY_STREAM_WRITE_BEGIN_ACT_NAME).run_async(path, False)).value


async def _publish_next(talon, data):
    await _act(act_names.FS_BINARY_STREAM_WRITE_NEXT_ACT_NAME).run_async(talon, data)


async def _publish_finish(talon):
    await _act(act_names.FS_BINARY_STREAM_WRITE_FINISH_ACT_NAME).run_async(talon)


OPERATIONS = {'publish_begin': _publish_begin, 'publish_next': _publish_next,
              'publish_finish': _publish_finish, 'stat': _stat, 'lstat': _lstat, 'list': _list, 'read': _read, 'write': _write,
              'append': _append, 'mkdir': _mkdir, 'rmdir': _rmdir, 'unlink': _unlink, 'rename': _rename,
              'readlink': _readlink}


#: Арность и типы аргументов операций: проверяются до акта (запрос пришёл из недоверенного процесса).
SIGNATURES = {'publish_begin': (str,), 'publish_next': (str, bytes), 'publish_finish': (str,), 'stat': (str,), 'lstat': (str,), 'list': (str,), 'read': (str, int, (int, type(None))),
              'write': (str, bytes), 'append': (str, bytes), 'mkdir': (str,), 'rmdir': (str,), 'unlink': (str,),
              'rename': (str, str), 'readlink': (str,)}


def _well_formed(request):
    if not isinstance(request, tuple) or not request or request[0] not in OPERATIONS:
        return False
    operation, *args = request
    signature = SIGNATURES[operation]
    if len(args) != len(signature) or not all(isinstance(value, kinds) and not isinstance(value, bool)
                                              for value, kinds in zip(args, signature)):
        return False
    if operation == 'read' and (args[1] < 0 or (args[2] is not None and args[2] < 0)):
        return False
    return True


async def serve(request):
    """Запрос `sfs` → ответ (значения базового набора 078)."""
    if not _well_formed(request):
        return ('error', EINVAL, 'malformed file system request')
    operation, *args = request
    try:
        value = await OPERATIONS[operation](*args)
    except OSError as error:
        number = error.errno or EACCES
        return ('error', number, _standard_text(number))
    except ActRefusedError:
        return ('error', EACCES, PERMISSION_DENIED)
    return ('ok', value)
