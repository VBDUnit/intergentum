# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Домены `fs.*` и `fs.binary.*` — файловые акты ядра (041_builtin; арх 041 §11).

Ядро регистрирует их с порога публичными; модуль работы с файлами затеняет семейство целиком. Тела — функции
без замыканий; живые дескрипторы сессий и потоков живут в карантине под талонами. Категории: `filesystem`,
`local`, у мутирующих — `irreversible`. Классы синхронности: одноразовые и сессионные — синхронные (как
`fs.binary.*` по арх 041 §11), потоковые тройки — асинхронные (блокирующий шаг — в пуле слоя 006).
"""
import functools
import hashlib
import os
import shutil
import stat
import time

from kernel.acts.model import ActArgument, KIND_BARE, KIND_WRAPPED, PUBLIC, SYNC, ASYNC
from sync.threads import run_blocking

READ = ('filesystem', 'local')
WRITE = ('filesystem', 'local', 'irreversible')
#: Дедлайн одного блокирующего шага потоковой тройки в пуле — конечный (вечного ожидания не существует).
STEP_DEADLINE = 60.0
_MODES = {'read': 'rb', 'write': 'wb', 'rw': 'r+b', 'append': 'ab'}


def _path(path):
    if not isinstance(path, str) or not path:
        raise ValueError('путь — непустая строка')
    return path


def _data(data):
    if not isinstance(data, bytes):
        raise TypeError(f'данные — bytes, получено {type(data).__name__}')
    return data


def _deadline_sanity(seconds):
    stop_at = time.monotonic() + seconds
    return lambda: time.monotonic() < stop_at


def _diag(error, path):
    if isinstance(error, FileNotFoundError):
        return FileNotFoundError(f'файл не найден: {path}')
    if isinstance(error, PermissionError):
        return PermissionError(f'нет прав: {path}')
    if isinstance(error, IsADirectoryError):
        return IsADirectoryError(f'это папка, не файл: {path}')
    if isinstance(error, FileExistsError):
        return FileExistsError(f'уже существует: {path}')
    return error


# --- fs.file.* ---

def file_read(path):
    try:
        with open(_path(path), 'rb') as f:
            return f.read()
    except OSError as error:
        raise _diag(error, path) from None


def file_write(path, data, overwrite=True):
    _data(data)
    try:
        with open(_path(path), 'wb' if overwrite else 'xb') as f:
            return f.write(data)
    except OSError as error:
        raise _diag(error, path) from None


def file_append(path, data):
    _data(data)
    try:
        with open(_path(path), 'ab') as f:
            return f.write(data)
    except OSError as error:
        raise _diag(error, path) from None


def file_info(path):
    try:
        st = os.stat(_path(path))
    except OSError as error:
        raise _diag(error, path) from None
    return {'size': st.st_size, 'modified': st.st_mtime, 'created': st.st_ctime,
            'is_dir': stat.S_ISDIR(st.st_mode), 'is_file': stat.S_ISREG(st.st_mode), 'mode': st.st_mode}


def file_rename(source, target):
    try:
        os.replace(_path(source), _path(target))
    except OSError as error:
        raise _diag(error, source) from None
    return None


def file_delete(path):
    try:
        os.remove(_path(path))
    except OSError as error:
        raise _diag(error, path) from None
    return None


def file_exists(path):
    return os.path.exists(_path(path))


# --- fs.file.session.* (живой файл в карантине под талоном) ---

def session_open(path, mode='read', *, quarantine):
    if mode not in _MODES:
        raise ValueError(f'режим сессии — одно из {sorted(_MODES)}, получено {mode!r}')
    try:
        handle = open(_path(path), _MODES[mode])
    except OSError as error:
        raise _diag(error, path) from None
    return quarantine.issue_talon(handle)


def session_read(talon, length=-1, *, quarantine):
    return quarantine.by_talon(talon).read(length)


def session_write(talon, data, *, quarantine):
    return quarantine.by_talon(talon).write(_data(data))


def session_seek(talon, position, whence=0, *, quarantine):
    return quarantine.by_talon(talon).seek(position, whence)


def session_tell(talon, *, quarantine):
    return quarantine.by_talon(talon).tell()


def session_truncate(talon, size=None, *, quarantine):
    return quarantine.by_talon(talon).truncate(size)


def session_flush(talon, *, quarantine):
    quarantine.by_talon(talon).flush()
    return None


def session_close(talon, *, quarantine):
    quarantine.revoke_talon(talon).close()
    return None


# --- fs.dir.* / fs.drive.* ---

def dir_list(path):
    try:
        with os.scandir(_path(path)) as entries:
            out = []
            for entry in entries:
                try:
                    size = entry.stat().st_size if entry.is_file() else 0
                except OSError:
                    size = 0
                out.append({'name': entry.name, 'is_dir': entry.is_dir(), 'is_file': entry.is_file(), 'size': size})
            return out
    except OSError as error:
        raise _diag(error, path) from None


def dir_create(path, parents=True):
    try:
        os.makedirs(_path(path), exist_ok=True) if parents else os.mkdir(path)
    except OSError as error:
        raise _diag(error, path) from None
    return None


def dir_delete(path, recursive=False):
    try:
        shutil.rmtree(_path(path)) if recursive else os.rmdir(path)
    except OSError as error:
        raise _diag(error, path) from None
    return None


def drive_list():
    if os.name == 'nt':
        roots = [f'{letter}:\\' for letter in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ' if os.path.exists(f'{letter}:\\')]
    else:
        roots = ['/']
    out = []
    for root in roots:
        usage = shutil.disk_usage(root)
        out.append({'path': root, 'total': usage.total, 'used': usage.used, 'free': usage.free})
    return out


# --- fs.binary.* ---

def binary_read(path, offset=0, length=None):
    try:
        with open(_path(path), 'rb') as f:
            if offset:
                f.seek(offset)
            return f.read() if length is None else f.read(length)
    except OSError as error:
        raise _diag(error, path) from None


def binary_write(path, data, overwrite=True):
    return file_write(path, data, overwrite)


def binary_append(path, data):
    return file_append(path, data)


def binary_patch(path, offset, data):
    _data(data)
    try:
        with open(_path(path), 'r+b') as f:
            f.seek(offset)
            return f.write(data)
    except OSError as error:
        raise _diag(error, path) from None


def binary_probe(path, count=512):
    return binary_read(path, 0, count)


def binary_hash(path, algorithm='sha256', chunk_size=1 << 20):
    try:
        digest = hashlib.new(algorithm)
    except ValueError:
        raise ValueError(f'неизвестный алгоритм хеша: {algorithm}') from None
    try:
        with open(_path(path), 'rb') as f:
            while True:
                chunk = f.read(chunk_size)
                if not chunk:
                    return digest.hexdigest()
                digest.update(chunk)
    except OSError as error:
        raise _diag(error, path) from None


def binary_scan_signature(path, signature, max_hits=1, forward=True, start=0, mask=None):
    """Позиции байтовой последовательности; `mask` — bytes той же длины, 0 — безразличный байт."""
    _data(signature)
    if not signature:
        raise ValueError('сигнатура — непустые байты')
    if mask is not None and (not isinstance(mask, bytes) or len(mask) != len(signature)):
        raise ValueError('маска — bytes той же длины, что сигнатура')
    data = binary_read(path)
    hits = []
    span = len(signature)
    positions = range(start, len(data) - span + 1) if forward else range(min(start, len(data) - span), -1, -1)
    for position in positions:
        window = data[position:position + span]
        if mask is None:
            match = window == signature
        else:
            match = all(m == 0 or a == b for a, b, m in zip(window, signature, mask))
        if match:
            hits.append(position)
            if len(hits) >= max_hits:
                break
    return hits


def binary_check_filled(path, byte_value, chunk_size=1 << 20):
    if not isinstance(byte_value, int) or not 0 <= byte_value <= 255:
        raise ValueError('значение байта — целое 0..255')
    try:
        with open(_path(path), 'rb') as f:
            while True:
                chunk = f.read(chunk_size)
                if not chunk:
                    return True
                if chunk.count(byte_value) != len(chunk):
                    return False
    except OSError as error:
        raise _diag(error, path) from None


# --- fs.binary.stream_read.* / stream_write.* (асинхронные тройки, шаг — в пуле) ---

def _open_for(path, mode):
    try:
        return open(_path(path), mode)
    except OSError as error:
        raise _diag(error, path) from None


async def stream_read_begin(path, chunk_size=1 << 20, *, quarantine):
    handle = await run_blocking(_open_for, path, 'rb', sanity=_deadline_sanity(STEP_DEADLINE))
    return quarantine.issue_talon((handle, chunk_size))


async def stream_read_next(talon, *, quarantine):
    """Следующий кусок или `None` в конце файла."""
    handle, chunk_size = quarantine.by_talon(talon)
    chunk = await run_blocking(handle.read, chunk_size, sanity=_deadline_sanity(STEP_DEADLINE))
    return chunk if chunk else None


async def stream_read_finish(talon, *, quarantine):
    handle, _ = quarantine.revoke_talon(talon)
    handle.close()
    return None


async def stream_write_begin(path, overwrite=True, *, quarantine):
    handle = await run_blocking(_open_for, path, 'wb' if overwrite else 'xb', sanity=_deadline_sanity(STEP_DEADLINE))
    return quarantine.issue_talon(handle)


async def stream_write_next(talon, data, *, quarantine):
    handle = quarantine.by_talon(talon)
    return await run_blocking(handle.write, _data(data), sanity=_deadline_sanity(STEP_DEADLINE))


async def stream_write_finish(talon, *, quarantine):
    handle = quarantine.revoke_talon(talon)
    handle.close()
    return None


# --- асинхронные двойники (арх 041 §11; 041_builtin «Классы синхронности»): то же тело в пуле слоя 006 ---

async def file_read_async(path):
    return await run_blocking(file_read, path, sanity=_deadline_sanity(STEP_DEADLINE))

async def file_write_async(path, data, overwrite=True):
    return await run_blocking(file_write, path, data, overwrite, sanity=_deadline_sanity(STEP_DEADLINE))

async def file_append_async(path, data):
    return await run_blocking(file_append, path, data, sanity=_deadline_sanity(STEP_DEADLINE))

async def file_info_async(path):
    return await run_blocking(file_info, path, sanity=_deadline_sanity(STEP_DEADLINE))

async def file_rename_async(source, target):
    return await run_blocking(file_rename, source, target, sanity=_deadline_sanity(STEP_DEADLINE))

async def file_delete_async(path):
    return await run_blocking(file_delete, path, sanity=_deadline_sanity(STEP_DEADLINE))

async def file_exists_async(path):
    return await run_blocking(file_exists, path, sanity=_deadline_sanity(STEP_DEADLINE))

async def session_open_async(path, mode='read', *, quarantine):
    return await run_blocking(functools.partial(session_open, path, mode, quarantine=quarantine), sanity=_deadline_sanity(STEP_DEADLINE))

async def session_read_async(talon, length=-1, *, quarantine):
    return await run_blocking(functools.partial(session_read, talon, length, quarantine=quarantine), sanity=_deadline_sanity(STEP_DEADLINE))

async def session_write_async(talon, data, *, quarantine):
    return await run_blocking(functools.partial(session_write, talon, data, quarantine=quarantine), sanity=_deadline_sanity(STEP_DEADLINE))

async def session_seek_async(talon, position, whence=0, *, quarantine):
    return await run_blocking(functools.partial(session_seek, talon, position, whence, quarantine=quarantine), sanity=_deadline_sanity(STEP_DEADLINE))

async def session_tell_async(talon, *, quarantine):
    return await run_blocking(functools.partial(session_tell, talon, quarantine=quarantine), sanity=_deadline_sanity(STEP_DEADLINE))

async def session_truncate_async(talon, size=None, *, quarantine):
    return await run_blocking(functools.partial(session_truncate, talon, size, quarantine=quarantine), sanity=_deadline_sanity(STEP_DEADLINE))

async def session_flush_async(talon, *, quarantine):
    return await run_blocking(functools.partial(session_flush, talon, quarantine=quarantine), sanity=_deadline_sanity(STEP_DEADLINE))

async def session_close_async(talon, *, quarantine):
    return await run_blocking(functools.partial(session_close, talon, quarantine=quarantine), sanity=_deadline_sanity(STEP_DEADLINE))

async def dir_list_async(path):
    return await run_blocking(dir_list, path, sanity=_deadline_sanity(STEP_DEADLINE))

async def dir_create_async(path, parents=True):
    return await run_blocking(dir_create, path, parents, sanity=_deadline_sanity(STEP_DEADLINE))

async def dir_delete_async(path, recursive=False):
    return await run_blocking(dir_delete, path, recursive, sanity=_deadline_sanity(STEP_DEADLINE))

async def drive_list_async():
    return await run_blocking(drive_list, sanity=_deadline_sanity(STEP_DEADLINE))

async def binary_read_async(path, offset=0, length=None):
    return await run_blocking(binary_read, path, offset, length, sanity=_deadline_sanity(STEP_DEADLINE))

async def binary_write_async(path, data, overwrite=True):
    return await run_blocking(binary_write, path, data, overwrite, sanity=_deadline_sanity(STEP_DEADLINE))

async def binary_append_async(path, data):
    return await run_blocking(binary_append, path, data, sanity=_deadline_sanity(STEP_DEADLINE))

async def binary_patch_async(path, offset, data):
    return await run_blocking(binary_patch, path, offset, data, sanity=_deadline_sanity(STEP_DEADLINE))

async def binary_probe_async(path, count=512):
    return await run_blocking(binary_probe, path, count, sanity=_deadline_sanity(STEP_DEADLINE))

async def binary_hash_async(path, algorithm='sha256', chunk_size=1048576):
    return await run_blocking(binary_hash, path, algorithm, chunk_size, sanity=_deadline_sanity(STEP_DEADLINE))

async def binary_scan_signature_async(path, signature, max_hits=1, forward=True, start=0, mask=None):
    return await run_blocking(binary_scan_signature, path, signature, max_hits, forward, start, mask, sanity=_deadline_sanity(STEP_DEADLINE))

async def binary_check_filled_async(path, byte_value, chunk_size=1048576):
    return await run_blocking(binary_check_filled, path, byte_value, chunk_size, sanity=_deadline_sanity(STEP_DEADLINE))


# --- обёртка актов, трогающих содержимое файлов: спросить менеджер блоков (арх 040 §6.2; концепт 010) ---

#: Акты, трогающие СОДЕРЖИМОЕ файла, — обёрнутые: `(позиции аргументов-путей, изменяет ли файл)`; у сессии
#: изменение зависит от режима (`'mode'`). Метаданные и папки (`fs.file.info/exists`, `fs.dir.*`) — голые.
GUARDED = {
    'fs.file.read': ((0,), False), 'fs.file.write': ((0,), True), 'fs.file.append': ((0,), True),
    'fs.file.rename': ((0, 1), True), 'fs.file.delete': ((0,), True), 'fs.file.session.open': ((0,), 'mode'),
    'fs.binary.read': ((0,), False), 'fs.binary.write': ((0,), True), 'fs.binary.append': ((0,), True),
    'fs.binary.patch': ((0,), True), 'fs.binary.probe': ((0,), False), 'fs.binary.hash': ((0,), False),
    'fs.binary.scan_signature': ((0,), False), 'fs.binary.check_filled': ((0,), False),
    'fs.binary.stream_read.begin': ((0,), False), 'fs.binary.stream_write.begin': ((0,), True),
}


def _guard(kernel, act_name, positions, mutating, *args, call_body, raise_external_touched):
    """Обёртка акта (внутренняя среда, замыкание над ядром легально): своп-файл → отказ, файл под блоком-ссылкой
    при изменении → предупреждение или отказ по настройке; затем тело с теми же аргументами (0 или 1 раз)."""
    if kernel.is_started('blocks'):
        blocks = kernel.subsystem('blocks')
        if mutating == 'mode':
            mutates = len(args) > 1 and args[1] != 'read'
        else:
            mutates = mutating
        for position in positions:
            if position < len(args) and isinstance(args[position], str):
                blocks.kernel_check_file_access_atomic(act_name, args[position], mutates)
    return call_body(*args)


def _wrapper_for(kernel, name):
    guarded = GUARDED.get(name)
    if guarded is None or kernel is None:
        return None
    positions, mutating = guarded
    return functools.partial(_guard, kernel, name, positions, mutating)


def _acts(kernel=None):
    from kernel.acts.builtin.providers import ActSpec
    P = ActArgument('path', kind='path')
    D = ActArgument('data', kind='bytes')
    T = ActArgument('talon', kind='talon')

    def spec(name, body, categories, description, arguments=(), sync=SYNC):
        wrapper = _wrapper_for(kernel, name)
        return ActSpec(name, body, categories, arguments, sync, description,
                       KIND_WRAPPED if wrapper is not None else KIND_BARE, PUBLIC, wrapper)
    specs = (
        spec('fs.file.read', file_read, READ, 'прочитать файл целиком', (P,)),
        spec('fs.file.write', file_write, WRITE, 'записать файл целиком', (P, D, ActArgument('overwrite', kind='bool'))),
        spec('fs.file.append', file_append, WRITE, 'дописать в конец файла', (P, D)),
        spec('fs.file.info', file_info, READ, 'метаданные файла', (P,)),
        spec('fs.file.rename', file_rename, WRITE, 'переименовать', (ActArgument('source', kind='path'),
                                                                    ActArgument('target', kind='path'))),
        spec('fs.file.delete', file_delete, WRITE, 'удалить файл', (P,)),
        spec('fs.file.exists', file_exists, READ, 'существует ли путь', (P,)),
        spec('fs.file.session.open', session_open, READ, 'открыть файловую сессию → талон',
             (P, ActArgument('mode', kind='str'))),
        spec('fs.file.session.read', session_read, READ, 'читать с текущей позиции', (T, ActArgument('length', kind='int'))),
        spec('fs.file.session.write', session_write, WRITE, 'писать с текущей позиции', (T, D)),
        spec('fs.file.session.seek', session_seek, READ, 'позиционирование',
             (T, ActArgument('position', kind='int'), ActArgument('whence', kind='int'))),
        spec('fs.file.session.tell', session_tell, READ, 'текущая позиция', (T,)),
        spec('fs.file.session.truncate', session_truncate, WRITE, 'усечение', (T, ActArgument('size', kind='int'))),
        spec('fs.file.session.flush', session_flush, WRITE, 'сброс буферов', (T,)),
        spec('fs.file.session.close', session_close, READ, 'закрыть сессию', (T,)),
        spec('fs.dir.list', dir_list, READ, 'содержимое папки', (P,)),
        spec('fs.dir.create', dir_create, WRITE, 'создать папку', (P, ActArgument('parents', kind='bool'))),
        spec('fs.dir.delete', dir_delete, WRITE, 'удалить папку', (P, ActArgument('recursive', kind='bool'))),
        spec('fs.drive.list', drive_list, READ, 'перечень носителей'),
        spec('fs.binary.read', binary_read, READ, 'кусок файла offset+length',
             (P, ActArgument('offset', kind='int'), ActArgument('length', kind='int'))),
        spec('fs.binary.write', binary_write, WRITE, 'записать байты', (P, D, ActArgument('overwrite', kind='bool'))),
        spec('fs.binary.append', binary_append, WRITE, 'дописать байты', (P, D)),
        spec('fs.binary.patch', binary_patch, WRITE, 'заменить диапазон байт', (P, ActArgument('offset', kind='int'), D)),
        spec('fs.binary.probe', binary_probe, READ, 'первые N байт', (P, ActArgument('count', kind='int'))),
        spec('fs.binary.hash', binary_hash, READ, 'хеш файла', (P, ActArgument('algorithm', kind='str'))),
        spec('fs.binary.scan_signature', binary_scan_signature, READ, 'поиск байтовой последовательности',
             (P, ActArgument('signature', kind='bytes'), ActArgument('max_hits', kind='int'),
              ActArgument('forward', kind='bool'), ActArgument('start', kind='int'), ActArgument('mask', kind='bytes'))),
        spec('fs.binary.check_filled', binary_check_filled, READ, 'все байты равны X', (P, ActArgument('byte_value', kind='int'))),
        spec('fs.binary.stream_read.begin', stream_read_begin, READ, 'начать потоковое чтение → талон',
             (P, ActArgument('chunk_size', kind='int')), ASYNC),
        spec('fs.binary.stream_read.next', stream_read_next, READ, 'следующий кусок или None', (T,), ASYNC),
        spec('fs.binary.stream_read.finish', stream_read_finish, READ, 'завершить потоковое чтение', (T,), ASYNC),
        spec('fs.binary.stream_write.begin', stream_write_begin, WRITE, 'начать потоковую запись → талон',
             (P, ActArgument('overwrite', kind='bool')), ASYNC),
        spec('fs.binary.stream_write.next', stream_write_next, WRITE, 'записать кусок', (T, D), ASYNC),
        spec('fs.binary.stream_write.finish', stream_write_finish, WRITE, 'завершить потоковую запись', (T,), ASYNC),
    )
    # Каждая синхронная операция существует и асинхронным двойником `<имя>_async` (то же тело в пуле); обёртка —
    # та же, что у синхронного (обёртка синхронна, тело двойника — async def, это допустимо у async-акта).
    twins = tuple(ActSpec(f'{s.name}_async', globals()[f'{s.body.__name__}_async'], s.categories, s.arguments, ASYNC,
                          f'{s.description} (асинхронно)', s.kind, PUBLIC,
                          _wrapper_for(kernel, s.name) if s.wrapper is not None else None)
                  for s in specs if s.sync == SYNC)
    return specs + twins


ACTS = _acts