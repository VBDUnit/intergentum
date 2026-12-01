# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Домены `fs.*` и `fs.binary.*` — файловые акты ядра (041_builtin; арх 041 §11).

Ядро регистрирует их с порога публичными; модуль работы с файлами затеняет семейство целиком. Тела — функции
без замыканий; живые дескрипторы сессий и потоков живут в карантине под талонами. Категории: `filesystem`,
`local`, у мутирующих — `irreversible`. Классы синхронности: одноразовые и сессионные — синхронные (как
`fs.binary.*` по арх 041 §11), потоковые тройки — асинхронные (блокирующий шаг — в пуле слоя 006).
"""
from kernel.acts.errors import ActRefusedValueError
import errno
import functools
import hashlib
import inspect
import os
import shutil
import stat

from kernel.action_context import action_context_snapshot, current_module
from kernel.acts import names as act_names
from kernel.acts.builtin._shared import (check_bytes, check_path, close_handle, step_sanity, diag, local_time as _local,
                                        read_window)
from kernel.acts.model import ActArgument, KIND_BARE, KIND_WRAPPED, PUBLIC, SYNC, ASYNC
from kernel.acts.results import (DirEntry, DriveInfo, FileInfo, LINK_KIND_DIR, LINK_KIND_FILE, LINK_KIND_OTHER,
                                 LINK_KIND_SYMLINK, LinkInfo, WATCH_CREATED, WATCH_DELETED, WATCH_MODIFIED,
                                 WATCH_RENAMED)
from kernel.acts.builtin.fs.tree_watch import (TREE_BATCH, tree_begin, tree_finish, tree_next, watch_begin,
                                               watch_finish, watch_next)
from kernel.acts.builtin.fs.write_handle import open_file
from sync.threads import run_blocking, run_blocking_acquire

READ = ('filesystem', 'local')
WRITE = ('filesystem', 'local', 'irreversible')
#: Дедлайн одного блокирующего шага потоковой тройки в пуле — конечный (вечного ожидания не существует).
STEP_DEADLINE = 60.0
#: Окно потокового чтения и хеширования — одно число на домен.
CHUNK_SIZE = 1 << 20
_MODES = {'read': 'rb', 'write': 'wb', 'rw': 'r+b', 'append': 'ab'}


# --- fs.file.* ---

def file_read(path):
    try:
        with open(check_path(path), 'rb') as f:
            return f.read()
    except OSError as error:
        raise diag(error, path) from None


def file_write(deny_multilink, path, data, overwrite=True):
    check_bytes(data)
    try:
        with open_file(check_path(path), 'wb' if overwrite else 'xb', deny_multilink) as f:
            return f.write(data)
    except OSError as error:
        raise diag(error, path) from None


def file_append(deny_multilink, path, data):
    check_bytes(data)
    try:
        with open_file(check_path(path), 'ab', deny_multilink) as f:
            return f.write(data)
    except OSError as error:
        raise diag(error, path) from None


def file_info(path):
    try:
        st = os.stat(check_path(path))
    except OSError as error:
        raise diag(error, path) from None
    return FileInfo(st.st_size, _local(st.st_mtime), _local(st.st_ctime), stat.S_ISDIR(st.st_mode),
                    stat.S_ISREG(st.st_mode), st.st_mode)


#: Бит «имя-заместитель» в теге точки повторной обработки Windows (`IsReparseTagNameSurrogate`): точка ведёт к другому
#: имени — символическая ссылка, точка соединения (`mklink /J`, создаётся без прав администратора). У облачных
#: заглушек (OneDrive «по запросу»), дедупликации и прочих точек его нет: они — сам файл, не ссылка.
REPARSE_TAG_NAME_SURROGATE = 0x20000000


def _is_link(st):
    """Имя — ссылка: символическая (POSIX и Windows) или точка повторной обработки Windows, ведущая к другому имени.
    `S_ISLNK` у точки соединения ложно — без второй проверки она видна обычной папкой, и обёртка правил SafeShell, и
    проверка «внутри ли папки» шли бы через неё наружу (письмо автора SafeShell 0.5.0, решение владельца 10.11)."""
    if stat.S_ISLNK(st.st_mode):
        return True
    attributes = getattr(st, 'st_file_attributes', 0)
    return bool(attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
                and getattr(st, 'st_reparse_tag', 0) & REPARSE_TAG_NAME_SURROGATE)


def file_link_info(path):
    """Имя без разыменования ссылок (`lstat`): вид имени и число имён файла; имени нет — `None`. Ссылка — и точка
    соединения Windows (`_is_link`)."""
    try:
        st = os.lstat(check_path(path))
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as error:
        raise diag(error, path) from None
    mode = st.st_mode
    if _is_link(st):
        kind = LINK_KIND_SYMLINK
    elif stat.S_ISREG(mode):
        kind = LINK_KIND_FILE
    elif stat.S_ISDIR(mode):
        kind = LINK_KIND_DIR
    else:
        kind = LINK_KIND_OTHER
    return LinkInfo(kind, st.st_nlink)


def file_rename(source, target):
    try:
        os.replace(check_path(source), check_path(target))
    except OSError as error:
        raise diag(error, source) from None
    return None


def file_delete(path):
    try:
        os.remove(check_path(path))
    except OSError as error:
        raise diag(error, path) from None
    return None


def file_exists(path):
    return os.path.exists(check_path(path))


# --- fs.file.session.* (живой файл в карантине под талоном) ---

def session_open(deny_multilink, path, mode='read', *, quarantine):
    handle = _open_session_file(path, mode, deny_multilink)
    return _issue_file(quarantine, handle)


def _open_session_file(path, mode, deny_multilink):
    if mode not in _MODES:
        raise ActRefusedValueError(f'режим сессии — одно из {sorted(_MODES)}, получено {mode!r}')
    return _open_for(path, _MODES[mode], deny_multilink)


def _issue_file(quarantine, handle):
    try:
        return quarantine.issue_talon(handle)
    except BaseException:
        handle.close()
        raise


def session_read(talon, length=-1, *, quarantine):
    return quarantine.by_talon(talon).read(length)


def session_write(talon, data, *, quarantine):
    return quarantine.by_talon(talon).write(check_bytes(data))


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

def dir_list(path, mtime=False):
    """Перечень папки; `mtime=True` — ещё и время изменения каждого элемента (решение владельца 24.10: опция,
    по умолчанию выключена — лишний `stat` на элемент)."""
    try:
        with os.scandir(check_path(path)) as entries:
            out = []
            for entry in entries:
                modified = None
                try:
                    size = entry.stat().st_size if entry.is_file() else 0
                    if mtime:
                        modified = _local(entry.stat().st_mtime)
                except OSError:
                    size = None                      # размер не узнать (файл исчез, нет прав): «0» был бы ложью (R-02)
                out.append(DirEntry(entry.name, entry.is_dir(), entry.is_file(), size, modified))
            return out
    except OSError as error:
        raise diag(error, path) from None


def dir_create(path, parents=True):
    path = check_path(path)                          # одна проверка пути на обе ветви (R-02)
    try:
        os.makedirs(path, exist_ok=True) if parents else os.mkdir(path)
    except OSError as error:
        raise diag(error, path) from None
    return None


def dir_delete(path, recursive=False):
    path = check_path(path)
    try:
        shutil.rmtree(path) if recursive else os.rmdir(path)
    except OSError as error:
        raise diag(error, path) from None
    return None


def drive_list():
    if os.name == 'nt':
        roots = [f'{letter}:\\' for letter in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ' if os.path.exists(f'{letter}:\\')]
    else:
        roots = ['/']
    out = []
    for root in roots:
        usage = shutil.disk_usage(root)
        out.append(DriveInfo(root, usage.total, usage.used, usage.free))
    return out


# --- fs.binary.* ---

def binary_read(path, offset=0, length=None):
    return read_window(path, offset, length)


def binary_read_protected(path, max_size):
    """Маленький файл целиком без окна между проверкой и чтением (решение владельца 04.11): открыть (на POSIX —
    неблокирующе, чтобы и FIFO не повесил открытие), по ТОМУ ЖЕ дескриптору проверить «обычный файл, не больше
    `max_size`», прочитать, перечитать тем же дескриптором и сверить хеш, размер и время изменения (файл менялся во
    время чтения — отказ)
    → `{data, size, mtime_ns, names, sha256}`; `names` — число имён (жёстких ссылок), `sha256` — хеш прочитанного."""
    if not isinstance(max_size, int) or isinstance(max_size, bool) or max_size < 0:
        raise ActRefusedValueError(f'max_size — целое ≥ 0, получено {max_size!r}')
    nonblock = getattr(os, 'O_NONBLOCK', 0)
    try:
        fd = os.open(check_path(path), os.O_RDONLY | getattr(os, 'O_BINARY', 0) | nonblock)
    except OSError as error:
        raise diag(error, path) from None
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            raise diag(OSError(errno.EINVAL, 'not a regular file', path), path)
        if before.st_size > max_size:
            raise diag(OSError(errno.EFBIG, f'the file is {before.st_size} bytes, above {max_size}', path), path)
        if nonblock:
            os.set_blocking(fd, True)
        parts, left = [], before.st_size + 1
        while left > 0:
            piece = os.read(fd, min(left, CHUNK_SIZE))
            if not piece:
                break
            parts.append(piece)
            left -= len(piece)
        data = b''.join(parts)
        digest = hashlib.sha256(data).hexdigest()
        # Повторное чтение тем же дескриптором и сверка хеша (решение владельца 04.11): время изменения можно
        # подделать или не заметить из-за его шага — содержимое не подделаешь.
        os.lseek(fd, 0, os.SEEK_SET)
        again = hashlib.sha256()
        while True:
            piece = os.read(fd, CHUNK_SIZE)
            if not piece:
                break
            again.update(piece)
        after = os.fstat(fd)
        if (len(data) != before.st_size or again.hexdigest() != digest
                or (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns)):
            raise diag(OSError(errno.EAGAIN, 'the file changed while it was read', path), path)
        return {'data': data, 'size': len(data), 'mtime_ns': before.st_mtime_ns, 'names': before.st_nlink,
                'sha256': digest}
    except OSError as error:
        raise diag(error, path) from None
    finally:
        os.close(fd)


def binary_write(deny_multilink, path, data, overwrite=True):
    return file_write(deny_multilink, path, data, overwrite)


def binary_append(deny_multilink, path, data):
    return file_append(deny_multilink, path, data)


def binary_patch(deny_multilink, path, offset, data):
    check_bytes(data)
    try:
        with open_file(check_path(path), 'r+b', deny_multilink) as f:
            f.seek(offset)
            return f.write(data)
    except OSError as error:
        raise diag(error, path) from None


def binary_probe(path, count=512):
    return binary_read(path, 0, count)


def binary_hash(path, algorithm='sha256', chunk_size=CHUNK_SIZE):
    try:
        digest = hashlib.new(algorithm)
    except ValueError:
        raise ActRefusedValueError(f'неизвестный алгоритм хеша: {algorithm}') from None
    try:
        with open(check_path(path), 'rb') as f:
            while True:
                chunk = f.read(chunk_size)
                if not chunk:
                    return digest.hexdigest()
                digest.update(chunk)
    except OSError as error:
        raise diag(error, path) from None


def _matches(window, offset, signature, mask):
    """Совпадение по маске в позиции окна: 0 в маске — безразличный байт."""
    return all(m == 0 or window[offset + i] == b for i, (b, m) in enumerate(zip(signature, mask)))


def _window_hits(window, first, last, signature, mask, forward):
    """Позиции начала вхождений внутри окна (смещения от его начала) в диапазоне `first..last`, в порядке поиска.
    Без маски — `bytes.find`/`rfind` (C), с маской — проверка позиций."""
    span = len(signature)
    if mask is None:
        if forward:
            index = window.find(signature, first, last + span)
            while index != -1:
                yield index
                index = window.find(signature, index + 1, last + span)
        else:
            index = window.rfind(signature, first, last + span)
            while index != -1:
                yield index
                index = window.rfind(signature, first, index + span - 1)
        return
    positions = range(first, last + 1) if forward else range(last, first - 1, -1)
    for offset in positions:
        if _matches(window, offset, signature, mask):
            yield offset


def binary_scan_signature(path, signature, max_hits=1, forward=True, start=None, mask=None):
    """Позиции байтовой последовательности; `mask` — bytes той же длины, 0 — безразличный байт. `start` — первая
    позиция поиска (включительно); `None` — с начала файла вперёд или с конца назад (ТЗ 1.15ж, пакет 4.14: N-03).
    Файл читается окнами `CHUNK_SIZE` с перекрытием «длина сигнатуры − 1»: целиком в память не поднимается, а
    вхождение на стыке двух окон видно целиком в одном из них (R-01)."""
    check_bytes(signature)
    if not signature:
        raise ActRefusedValueError('сигнатура — непустые байты')
    if mask is not None and (not isinstance(mask, bytes) or len(mask) != len(signature)):
        raise ActRefusedValueError('маска — bytes той же длины, что сигнатура')
    if start is not None and (isinstance(start, bool) or not isinstance(start, int) or start < 0):
        raise ActRefusedValueError(f'start — целое ≥ 0 или None, получено {start!r}')
    span = len(signature)
    hits = []
    try:
        with open(check_path(path), 'rb') as handle:
            size = os.fstat(handle.fileno()).st_size
            highest = size - span                    # последняя позиция, где сигнатура помещается целиком
            if highest < 0:
                return hits
            if forward:
                low = 0 if start is None else start
                while low <= highest and len(hits) < max_hits:
                    high = min(highest, low + CHUNK_SIZE - 1)
                    handle.seek(low)
                    window = handle.read(high - low + span)
                    for offset in _window_hits(window, 0, high - low, signature, mask, True):
                        hits.append(low + offset)
                        if len(hits) >= max_hits:
                            break
                    low = high + 1
            else:
                high = highest if start is None else min(start, highest)
                while high >= 0 and len(hits) < max_hits:
                    low = max(0, high - CHUNK_SIZE + 1)
                    handle.seek(low)
                    window = handle.read(high - low + span)
                    for offset in _window_hits(window, 0, high - low, signature, mask, False):
                        hits.append(low + offset)
                        if len(hits) >= max_hits:
                            break
                    high = low - 1
    except OSError as error:
        raise diag(error, path) from None
    return hits


def binary_check_filled(path, byte_value, chunk_size=CHUNK_SIZE):
    if not isinstance(byte_value, int) or not 0 <= byte_value <= 255:
        raise ActRefusedValueError('значение байта — целое 0..255')
    try:
        with open(check_path(path), 'rb') as f:
            while True:
                chunk = f.read(chunk_size)
                if not chunk:
                    return True
                if chunk.count(byte_value) != len(chunk):
                    return False
    except OSError as error:
        raise diag(error, path) from None


# --- fs.binary.stream_read.* / stream_write.* (асинхронные тройки, шаг — в пуле) ---

def _open_for(path, mode, deny_multilink=True):
    try:
        return open_file(check_path(path), mode, deny_multilink)
    except OSError as error:
        raise diag(error, path) from None


async def stream_read_begin(path, chunk_size=CHUNK_SIZE, *, quarantine):
    handle = await run_blocking_acquire(_open_for, path, 'rb', release=close_handle, sanity=step_sanity(STEP_DEADLINE),
                                        release_sanity=step_sanity(STEP_DEADLINE))
    return quarantine.issue_talon((handle, chunk_size))


async def stream_read_next(talon, *, quarantine):
    """Следующий кусок или `None` в конце файла."""
    handle, chunk_size = quarantine.by_talon(talon)
    chunk = await run_blocking(handle.read, chunk_size, sanity=step_sanity(STEP_DEADLINE))
    return chunk if chunk else None


async def stream_read_finish(talon, *, quarantine):
    handle, _ = quarantine.revoke_talon(talon)
    handle.close()
    return None


async def stream_write_begin(deny_multilink, path, overwrite=True, *, quarantine):
    handle = await run_blocking_acquire(_open_for, path, 'wb' if overwrite else 'xb', deny_multilink,
                                        release=close_handle,
                                        sanity=step_sanity(STEP_DEADLINE), release_sanity=step_sanity(STEP_DEADLINE))
    return _issue_file(quarantine, handle)


async def stream_write_next(talon, data, *, quarantine):
    handle = quarantine.by_talon(talon)
    return await run_blocking(handle.write, check_bytes(data), sanity=step_sanity(STEP_DEADLINE))


async def stream_write_finish(talon, *, quarantine):
    handle = quarantine.revoke_talon(talon)
    handle.close()
    return None


# --- асинхронные двойники (арх 041 §11; 041_builtin «Классы синхронности»): то же тело в пуле слоя 006 ---

async def file_read_async(path):
    return await run_blocking(file_read, path, sanity=step_sanity(STEP_DEADLINE))

async def file_write_async(deny_multilink, path, data, overwrite=True):
    return await run_blocking(file_write, deny_multilink, path, data, overwrite, sanity=step_sanity(STEP_DEADLINE))

async def file_append_async(deny_multilink, path, data):
    return await run_blocking(file_append, deny_multilink, path, data, sanity=step_sanity(STEP_DEADLINE))

async def file_info_async(path):
    return await run_blocking(file_info, path, sanity=step_sanity(STEP_DEADLINE))


async def file_link_info_async(path):
    return await run_blocking(file_link_info, path, sanity=step_sanity(STEP_DEADLINE))

async def file_rename_async(source, target):
    return await run_blocking(file_rename, source, target, sanity=step_sanity(STEP_DEADLINE))

async def file_delete_async(path):
    return await run_blocking(file_delete, path, sanity=step_sanity(STEP_DEADLINE))

async def file_exists_async(path):
    return await run_blocking(file_exists, path, sanity=step_sanity(STEP_DEADLINE))

async def session_open_async(deny_multilink, path, mode='read', *, quarantine):
    handle = await run_blocking_acquire(_open_session_file, path, mode, deny_multilink, release=close_handle,
                                        sanity=step_sanity(STEP_DEADLINE), release_sanity=step_sanity(STEP_DEADLINE))
    return _issue_file(quarantine, handle)

async def session_read_async(talon, length=-1, *, quarantine):
    return await run_blocking(functools.partial(session_read, talon, length, quarantine=quarantine), sanity=step_sanity(STEP_DEADLINE))

async def session_write_async(talon, data, *, quarantine):
    return await run_blocking(functools.partial(session_write, talon, data, quarantine=quarantine), sanity=step_sanity(STEP_DEADLINE))

async def session_seek_async(talon, position, whence=0, *, quarantine):
    return await run_blocking(functools.partial(session_seek, talon, position, whence, quarantine=quarantine), sanity=step_sanity(STEP_DEADLINE))

async def session_tell_async(talon, *, quarantine):
    return await run_blocking(functools.partial(session_tell, talon, quarantine=quarantine), sanity=step_sanity(STEP_DEADLINE))

async def session_truncate_async(talon, size=None, *, quarantine):
    return await run_blocking(functools.partial(session_truncate, talon, size, quarantine=quarantine), sanity=step_sanity(STEP_DEADLINE))

async def session_flush_async(talon, *, quarantine):
    return await run_blocking(functools.partial(session_flush, talon, quarantine=quarantine), sanity=step_sanity(STEP_DEADLINE))

async def session_close_async(talon, *, quarantine):
    return await run_blocking(functools.partial(session_close, talon, quarantine=quarantine), sanity=step_sanity(STEP_DEADLINE))

async def dir_list_async(path, mtime=False):
    return await run_blocking(dir_list, path, mtime, sanity=step_sanity(STEP_DEADLINE))

async def dir_create_async(path, parents=True):
    return await run_blocking(dir_create, path, parents, sanity=step_sanity(STEP_DEADLINE))

async def dir_delete_async(path, recursive=False):
    return await run_blocking(dir_delete, path, recursive, sanity=step_sanity(STEP_DEADLINE))

async def drive_list_async():
    return await run_blocking(drive_list, sanity=step_sanity(STEP_DEADLINE))

async def binary_read_async(path, offset=0, length=None):
    return await run_blocking(binary_read, path, offset, length, sanity=step_sanity(STEP_DEADLINE))

async def binary_read_protected_async(path, max_size):
    return await run_blocking(binary_read_protected, path, max_size, sanity=step_sanity(STEP_DEADLINE))

async def binary_write_async(deny_multilink, path, data, overwrite=True):
    return await run_blocking(binary_write, deny_multilink, path, data, overwrite, sanity=step_sanity(STEP_DEADLINE))

async def binary_append_async(deny_multilink, path, data):
    return await run_blocking(binary_append, deny_multilink, path, data, sanity=step_sanity(STEP_DEADLINE))

async def binary_patch_async(deny_multilink, path, offset, data):
    return await run_blocking(binary_patch, deny_multilink, path, offset, data, sanity=step_sanity(STEP_DEADLINE))

async def binary_probe_async(path, count=512):
    return await run_blocking(binary_probe, path, count, sanity=step_sanity(STEP_DEADLINE))

async def binary_hash_async(path, algorithm='sha256', chunk_size=CHUNK_SIZE):
    return await run_blocking(binary_hash, path, algorithm, chunk_size, sanity=step_sanity(STEP_DEADLINE))

async def binary_scan_signature_async(path, signature, max_hits=1, forward=True, start=None, mask=None):
    return await run_blocking(binary_scan_signature, path, signature, max_hits, forward, start, mask, sanity=step_sanity(STEP_DEADLINE))

async def binary_check_filled_async(path, byte_value, chunk_size=CHUNK_SIZE):
    return await run_blocking(binary_check_filled, path, byte_value, chunk_size, sanity=step_sanity(STEP_DEADLINE))


async def tree_begin_async(path, recursive=True, mtime=False, *, quarantine):
    return await run_blocking(functools.partial(tree_begin, path, recursive, mtime, quarantine=quarantine), sanity=step_sanity(STEP_DEADLINE))

async def tree_next_async(talon, *, quarantine):
    return await run_blocking(functools.partial(tree_next, talon, quarantine=quarantine), sanity=step_sanity(STEP_DEADLINE))

async def tree_finish_async(talon, *, quarantine):
    return await run_blocking(functools.partial(tree_finish, talon, quarantine=quarantine), sanity=step_sanity(STEP_DEADLINE))

async def watch_begin_async(path, recursive=False, *, quarantine):
    return await run_blocking(functools.partial(watch_begin, path, recursive, quarantine=quarantine), sanity=step_sanity(STEP_DEADLINE))

async def watch_next_async(talon, *, quarantine):
    return await run_blocking(functools.partial(watch_next, talon, quarantine=quarantine), sanity=step_sanity(STEP_DEADLINE))

async def watch_finish_async(talon, *, quarantine):
    return await run_blocking(functools.partial(watch_finish, talon, quarantine=quarantine), sanity=step_sanity(STEP_DEADLINE))


# --- обёртка актов, трогающих содержимое файлов: спросить менеджер блоков (арх 040 §6.2; концепт 010) ---

#: Акты, трогающие СОДЕРЖИМОЕ файла, — обёрнутые: `(позиции аргументов-путей, изменяет ли файл)`; у сессии
#: изменение зависит от режима (`'mode'`). Метаданные и папки (`fs.file.info/link_info/exists`, `fs.dir.*`) — без
#: проверки блоков.
GUARDED = {
    act_names.FS_FILE_READ_ACT_NAME: ((0,), False), act_names.FS_FILE_WRITE_ACT_NAME: ((0,), True), act_names.FS_FILE_APPEND_ACT_NAME: ((0,), True),
    act_names.FS_FILE_RENAME_ACT_NAME: ((0, 1), True), act_names.FS_FILE_DELETE_ACT_NAME: ((0,), True), act_names.FS_FILE_SESSION_OPEN_ACT_NAME: ((0,), 'mode'),
    act_names.FS_BINARY_READ_ACT_NAME: ((0,), False), act_names.FS_BINARY_READ_PROTECTED_ACT_NAME: ((0,), False),
    act_names.FS_BINARY_WRITE_ACT_NAME: ((0,), True), act_names.FS_BINARY_APPEND_ACT_NAME: ((0,), True),
    act_names.FS_BINARY_PATCH_ACT_NAME: ((0,), True), act_names.FS_BINARY_PROBE_ACT_NAME: ((0,), False), act_names.FS_BINARY_HASH_ACT_NAME: ((0,), False),
    act_names.FS_BINARY_SCAN_SIGNATURE_ACT_NAME: ((0,), False), act_names.FS_BINARY_CHECK_FILLED_ACT_NAME: ((0,), False),
    act_names.FS_BINARY_STREAM_READ_BEGIN_ACT_NAME: ((0,), False), act_names.FS_BINARY_STREAM_WRITE_BEGIN_ACT_NAME: ((0,), True),
}

#: Учёт изменений для наблюдателя ФС ядра (ТЗ `TZ_kernel_fs_watcher` §1.3): акт → роль. `path` — пути из аргумента
#: 0; `rename` — старый и новый; `dir_delete` — папка с поддеревом по флагу; `open` — пишущая сессия открывается
#: (путь запомнить за талоном); `step` — шаг пишущей сессии по талону; `close` — закрытие (талон забыть). Каждый шаг —
#: отдельная «запись в полёте»: отметка до тела, снятие при любом исходе, записка с отпечатком после — при успехе.
WATCHED = {
    act_names.FS_FILE_WRITE_ACT_NAME: 'path', act_names.FS_FILE_APPEND_ACT_NAME: 'path',
    act_names.FS_FILE_DELETE_ACT_NAME: 'path', act_names.FS_FILE_RENAME_ACT_NAME: 'rename',
    act_names.FS_BINARY_WRITE_ACT_NAME: 'path', act_names.FS_BINARY_APPEND_ACT_NAME: 'path',
    act_names.FS_BINARY_PATCH_ACT_NAME: 'path', act_names.FS_DIR_CREATE_ACT_NAME: 'path',
    act_names.FS_DIR_DELETE_ACT_NAME: 'dir_delete',
    act_names.FS_FILE_SESSION_OPEN_ACT_NAME: 'open', act_names.FS_BINARY_STREAM_WRITE_BEGIN_ACT_NAME: 'open',
    act_names.FS_FILE_SESSION_WRITE_ACT_NAME: 'step', act_names.FS_FILE_SESSION_TRUNCATE_ACT_NAME: 'step',
    act_names.FS_FILE_SESSION_FLUSH_ACT_NAME: 'step', act_names.FS_BINARY_STREAM_WRITE_NEXT_ACT_NAME: 'step',
    act_names.FS_FILE_SESSION_CLOSE_ACT_NAME: 'close', act_names.FS_BINARY_STREAM_WRITE_FINISH_ACT_NAME: 'close',
}


# Только тела, открывающие файл для изменения, получают политику ядра первым внутренним аргументом.
_WRITE_OPENS = frozenset((
    act_names.FS_FILE_WRITE_ACT_NAME, act_names.FS_FILE_APPEND_ACT_NAME, act_names.FS_FILE_SESSION_OPEN_ACT_NAME,
    act_names.FS_BINARY_WRITE_ACT_NAME, act_names.FS_BINARY_APPEND_ACT_NAME, act_names.FS_BINARY_PATCH_ACT_NAME,
    act_names.FS_BINARY_STREAM_WRITE_BEGIN_ACT_NAME,
))


def _guard(kernel, act_name, *args, call_body, raise_external_touched):
    """Обёртка акта (внутренняя среда, замыкание над ядром легально): своп-файл или файл защищённых настроек
    модуля → отказ, файл под блоком-ссылкой
    при изменении → предупреждение или отказ по настройке; учёт записи для наблюдателя ФС; затем тело с теми же
    аргументами (0 или 1 раз)."""
    if act_name in _WRITE_OPENS:
        policy = kernel.settings.fs_deny_multilink_write if kernel is not None else True
        call_body = functools.partial(call_body, policy)
    if kernel is None:
        return call_body(*args)
    if act_name == act_names.FS_BINARY_READ_PROTECTED_ACT_NAME and len(args) > 1 and isinstance(args[1], int):
        # Потолок ядра (`fs_read_protected_max_bytes`): аргумент его не поднимает — только опускает.
        args = (args[0], min(args[1], kernel.settings.fs_read_protected_max_bytes)) + tuple(args[2:])
    guarded = GUARDED.get(act_name)
    if guarded is not None and kernel.is_started('blocks'):
        positions, mutating = guarded
        blocks = kernel.subsystem('blocks')
        if mutating == 'mode':
            mutates = len(args) > 1 and args[1] != 'read'
        else:
            mutates = mutating
        for position in positions:
            if position < len(args) and isinstance(args[position], str):
                blocks.kernel_check_file_access_atomic(act_name, args[position], mutates)
    role = WATCHED.get(act_name)
    if role is None or not kernel.is_started('file_watch'):
        return call_body(*args)
    return _accounted(kernel.subsystem('file_watch'), act_name, role, args, call_body)


def _accounted(watch, act_name, role, args, call_body):
    """Тело под учётом наблюдателя: отпечатки до, отметка «в полёте», тело, записка и снятие отметки — и для
    асинхронного тела (обёртка вернула ожидаемое — учёт кончается после его ожидания)."""
    talon = args[0] if role in ('step', 'close') and args else None
    if role == 'open':
        writing = act_name != act_names.FS_FILE_SESSION_OPEN_ACT_NAME or (len(args) > 1 and args[1] != 'read')
        if not writing:
            return call_body(*args)
        paths = (args[0],)
    elif role in ('step', 'close'):
        path = watch.session_path(talon) if isinstance(talon, str) else None
        if path is None:
            return call_body(*args)                    # читающая сессия — изменений нет
        paths = (path,)
    elif role == 'rename':
        paths = tuple(args[:2])
    else:
        paths = (args[0],)
    if not all(isinstance(path, str) for path in paths):
        return call_body(*args)                        # тело само откажет на негодном аргументе
    active = watch.active()
    before = {path: watch.stamp(path) for path in paths} if active else None
    if active:
        watch.begin_write(paths)

    def finished(result):
        if role == 'open':
            watch.remember_session(result, paths[0])
        elif role == 'close':
            watch.forget_session(talon)
        if active:
            watch.end_write(paths, _notes(watch, role, args, paths, before))

    def failed():
        if active:
            watch.end_write(paths, ())

    try:
        result = call_body(*args)
    except BaseException:
        failed()
        raise
    if inspect.isawaitable(result):
        return _await_accounted(result, finished, failed)
    finished(result)
    return result


async def _await_accounted(awaitable, finished, failed):
    try:
        result = await awaitable
    except BaseException:
        failed()
        raise
    finished(result)
    return result


def _notes(watch, role, args, paths, before):
    """Записки об изменениях по отпечаткам до и после; автор — кадр вызывающего акта."""
    activity = next((frame.activity for frame in reversed(action_context_snapshot()) if frame.activity is not None),
                    None)
    author = (current_module(), None if activity is None else activity.value)
    after = {path: watch.stamp(path) for path in paths}
    if role == 'rename':
        old, new = paths
        stamp = after[new]
        return (watch.note(new, WATCH_RENAMED, stamp is not None and tuple(stamp) == (None, None), stamp, author,
                           old_path=old),)
    if role == 'dir_delete':
        recursive = len(args) > 1 and bool(args[1])
        return (watch.note(paths[0], WATCH_DELETED, True, after[paths[0]], author, subtree=recursive),)
    notes = []
    for path in paths:
        old, new = before[path], after[path]
        if old == new:
            continue                                   # шаг ничего не изменил на диске (запись осела в буфере)
        kind = WATCH_CREATED if old is None else WATCH_DELETED if new is None else WATCH_MODIFIED
        stamp = new if new is not None else old
        notes.append(watch.note(path, kind, tuple(stamp) == (None, None), new, author))
    return tuple(notes)


def _wrapper_for(kernel, name):
    if kernel is None and name not in _WRITE_OPENS:
        return None
    if name not in GUARDED and name not in WATCHED:
        return None
    return functools.partial(_guard, kernel, name)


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
        spec(act_names.FS_FILE_READ_ACT_NAME, file_read, READ, 'прочитать файл целиком', (P,)),
        spec(act_names.FS_FILE_WRITE_ACT_NAME, file_write, WRITE, 'записать файл целиком', (P, D, ActArgument('overwrite', kind='bool'))),
        spec(act_names.FS_FILE_APPEND_ACT_NAME, file_append, WRITE, 'дописать в конец файла', (P, D)),
        spec(act_names.FS_FILE_INFO_ACT_NAME, file_info, READ, 'метаданные файла', (P,)),
        spec(act_names.FS_FILE_LINK_INFO_ACT_NAME, file_link_info, READ, 'вид имени и число имён — без разыменования',
             (P,)),
        spec(act_names.FS_FILE_RENAME_ACT_NAME, file_rename, WRITE, 'переименовать', (ActArgument('source', kind='path'),
                                                                    ActArgument('target', kind='path'))),
        spec(act_names.FS_FILE_DELETE_ACT_NAME, file_delete, WRITE, 'удалить файл', (P,)),
        spec(act_names.FS_FILE_EXISTS_ACT_NAME, file_exists, READ, 'существует ли путь', (P,)),
        spec(act_names.FS_FILE_SESSION_OPEN_ACT_NAME, session_open, READ, 'открыть файловую сессию → талон',
             (P, ActArgument('mode', kind='str'))),
        spec(act_names.FS_FILE_SESSION_READ_ACT_NAME, session_read, READ, 'читать с текущей позиции', (T, ActArgument('length', kind='int'))),
        spec(act_names.FS_FILE_SESSION_WRITE_ACT_NAME, session_write, WRITE, 'писать с текущей позиции', (T, D)),
        spec(act_names.FS_FILE_SESSION_SEEK_ACT_NAME, session_seek, READ, 'позиционирование',
             (T, ActArgument('position', kind='int'), ActArgument('whence', kind='int'))),
        spec(act_names.FS_FILE_SESSION_TELL_ACT_NAME, session_tell, READ, 'текущая позиция', (T,)),
        spec(act_names.FS_FILE_SESSION_TRUNCATE_ACT_NAME, session_truncate, WRITE, 'усечение', (T, ActArgument('size', kind='int'))),
        spec(act_names.FS_FILE_SESSION_FLUSH_ACT_NAME, session_flush, WRITE, 'сброс буферов', (T,)),
        spec(act_names.FS_FILE_SESSION_CLOSE_ACT_NAME, session_close, READ, 'закрыть сессию', (T,)),
        spec(act_names.FS_DIR_LIST_ACT_NAME, dir_list, READ, 'содержимое папки; mtime — с временем изменения',
             (P, ActArgument('mtime', kind='bool'))),
        spec(act_names.FS_DIR_CREATE_ACT_NAME, dir_create, WRITE, 'создать папку', (P, ActArgument('parents', kind='bool'))),
        spec(act_names.FS_DIR_DELETE_ACT_NAME, dir_delete, WRITE, 'удалить папку', (P, ActArgument('recursive', kind='bool'))),
        spec(act_names.FS_DRIVE_LIST_ACT_NAME, drive_list, READ, 'перечень носителей'),
        spec(act_names.FS_BINARY_READ_ACT_NAME, binary_read, READ, 'кусок файла offset+length',
             (P, ActArgument('offset', kind='int'), ActArgument('length', kind='int'))),
        spec(act_names.FS_BINARY_READ_PROTECTED_ACT_NAME, binary_read_protected, READ,
             'маленький файл целиком по одному дескриптору: обычный файл, не больше max_size, не менялся при чтении → '
             '{data, size, mtime_ns, names, sha256}', (P, ActArgument('max_size', kind='int'))),
        spec(act_names.FS_BINARY_WRITE_ACT_NAME, binary_write, WRITE, 'записать байты', (P, D, ActArgument('overwrite', kind='bool'))),
        spec(act_names.FS_BINARY_APPEND_ACT_NAME, binary_append, WRITE, 'дописать байты', (P, D)),
        spec(act_names.FS_BINARY_PATCH_ACT_NAME, binary_patch, WRITE, 'заменить диапазон байт', (P, ActArgument('offset', kind='int'), D)),
        spec(act_names.FS_BINARY_PROBE_ACT_NAME, binary_probe, READ, 'первые N байт', (P, ActArgument('count', kind='int'))),
        spec(act_names.FS_BINARY_HASH_ACT_NAME, binary_hash, READ, 'хеш файла', (P, ActArgument('algorithm', kind='str'))),
        spec(act_names.FS_BINARY_SCAN_SIGNATURE_ACT_NAME, binary_scan_signature, READ, 'поиск байтовой последовательности',
             (P, ActArgument('signature', kind='bytes'), ActArgument('max_hits', kind='int'),
              ActArgument('forward', kind='bool'), ActArgument('start', kind='int'), ActArgument('mask', kind='bytes'))),
        spec(act_names.FS_BINARY_CHECK_FILLED_ACT_NAME, binary_check_filled, READ, 'все байты равны X', (P, ActArgument('byte_value', kind='int'))),
        spec(act_names.FS_BINARY_STREAM_READ_BEGIN_ACT_NAME, stream_read_begin, READ, 'начать потоковое чтение → талон',
             (P, ActArgument('chunk_size', kind='int')), ASYNC),
        spec(act_names.FS_BINARY_STREAM_READ_NEXT_ACT_NAME, stream_read_next, READ, 'следующий кусок или None', (T,), ASYNC),
        spec(act_names.FS_BINARY_STREAM_READ_FINISH_ACT_NAME, stream_read_finish, READ, 'завершить потоковое чтение', (T,), ASYNC),
        spec(act_names.FS_BINARY_STREAM_WRITE_BEGIN_ACT_NAME, stream_write_begin, WRITE, 'начать потоковую запись → талон',
             (P, ActArgument('overwrite', kind='bool')), ASYNC),
        spec(act_names.FS_BINARY_STREAM_WRITE_NEXT_ACT_NAME, stream_write_next, WRITE, 'записать кусок', (T, D), ASYNC),
        spec(act_names.FS_BINARY_STREAM_WRITE_FINISH_ACT_NAME, stream_write_finish, WRITE, 'завершить потоковую запись', (T,), ASYNC),
        spec(act_names.FS_TREE_BEGIN_ACT_NAME, tree_begin, READ, 'начать обход дерева папки → талон',
             (P, ActArgument('recursive', kind='bool'), ActArgument('mtime', kind='bool'))),
        spec(act_names.FS_TREE_NEXT_ACT_NAME, tree_next, READ, f'следующие до {TREE_BATCH} записей обхода; пусто — конец',
             (T,)),
        spec(act_names.FS_TREE_FINISH_ACT_NAME, tree_finish, READ, 'завершить обход', (T,)),
        spec(act_names.FS_WATCH_BEGIN_ACT_NAME, watch_begin, READ, 'нативное наблюдение за путём → талон; нет — ENOTSUP',
             (P, ActArgument('recursive', kind='bool'))),
        spec(act_names.FS_WATCH_NEXT_ACT_NAME, watch_next, READ, 'накопленные события наблюдения без ожидания', (T,)),
        spec(act_names.FS_WATCH_FINISH_ACT_NAME, watch_finish, READ, 'остановить наблюдение', (T,)),
    )
    # Каждая синхронная операция существует и асинхронным двойником `<имя>_async` (то же тело в пуле); обёртка —
    # та же, что у синхронного (обёртка синхронна, тело двойника — async def, это допустимо у async-акта).
    twins = tuple(ActSpec(act_names.async_twin(s.name), globals()[f'{s.body.__name__}_async'], s.categories, s.arguments, ASYNC,
                          f'{s.description} (асинхронно)', s.kind, PUBLIC,
                          _wrapper_for(kernel, s.name) if s.wrapper is not None else None)
                  for s in specs if s.sync == SYNC)
    return specs + twins


ACTS = _acts