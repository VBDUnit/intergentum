# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Домен `block.*` — приватные акты ядра для тел блоков на диске (041_builtin «block»; концепт 010).

Регистрирует ядро с порога, видимость `private`: модулю их не найти, не позвать, не затенить — через них не
обойти виртуализацию лент; события исполнения идут всем (перехват и подмена — прозрачное шифрование свопа, моки
в тестах). Голые (`sync`/`async`), никогда обёрнутые. Граница — байты и талоны: тела о блоках не знают.
Тела — функции без замыканий; живые дескрипторы и наблюдатели — в карантине ядра под талонами. Единственное
место ядра (вместе с `fs` и `sys`), где `open`/`os` легальны. Категории: `filesystem`, `local`, у пишущих —
`irreversible`; `block.stat` — атомарный акт (только спрашивает ОС из памяти).
"""
from kernel.acts.errors import ActRefusedTypeError, ActRefusedValueError
import functools
import os
import sys

from kernel.acts import names as act_names
from kernel.acts.builtin._shared import check_path, close_handle, step_sanity, diag, open_at, read_window
from kernel.acts.builtin.block import watchers
from kernel.acts.model import ASYNC, KIND_ATOMIC, KIND_BARE, PRIVATE, SYNC, ActArgument
from kernel.acts.results import FileStamp
from sync.threads import run_blocking, run_blocking_acquire

READ = ('filesystem', 'local')
WRITE = ('filesystem', 'local', 'irreversible')
#: Дедлайн одного блокирующего шага в пуле: 60 с — на порядки больше честного окна в 4 МиБ даже на сетевом диске;
#: вечного ожидания не существует.
STEP_DEADLINE = 60.0


# --- block.stat: отпечаток целостности (атомарный акт) ---

def stat(path):
    """`FileStamp(размер, mtime_ns)` файла; файла нет — диагностируемая `FileNotFoundError`."""
    try:
        st = os.stat(check_path(path))
    except OSError as error:
        raise diag(error, path) from None
    return FileStamp(st.st_size, st.st_mtime_ns)


# --- block.read.begin/next/finish: чтение диапазона окнами (своп либо файл-ссылка) ---

async def read_begin(path, offset, length, window, *, quarantine):
    """Открыть файл на чтение `length` байт со смещения `offset` окнами по `window` → талон."""
    for label, value in (('offset', offset), ('length', length), ('window', window)):
        if not isinstance(value, int) or value < 0:
            raise ActRefusedValueError(f'block.read.begin: {label} — целое ≥ 0, получено {value!r}')
    if window == 0:
        raise ActRefusedValueError('block.read.begin: окно — целое ≥ 1')
    handle = await run_blocking_acquire(open_at, path, offset, release=close_handle, sanity=step_sanity(STEP_DEADLINE),
                                        release_sanity=step_sanity(STEP_DEADLINE))
    # Состояние сессии — список (изменяемый): [дескриптор, осталось байт, окно].
    return quarantine.issue_talon([handle, length, window])


async def read_next(talon, *, quarantine):
    """Следующее окно или `None`, когда диапазон исчерпан или файл кончился."""
    session = quarantine.by_talon(talon)
    handle, remaining, window = session
    if remaining <= 0:
        return None
    piece = await run_blocking(handle.read, min(window, remaining), sanity=step_sanity(STEP_DEADLINE))
    if not piece:
        session[1] = 0
        return None
    session[1] = remaining - len(piece)
    return piece


def read_finish(talon, *, quarantine):
    """Закрыть файл (синхронный акт — зовётся из `finally` при отмене чтения)."""
    handle, _, _ = quarantine.revoke_talon(talon)
    handle.close()
    return None


# --- block.write.begin/next/finish: запись тела в своп-файл (временный файл → атомарная замена) ---

def _open_tmp(tmp_path):
    directory = os.path.dirname(check_path(tmp_path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    try:
        return open(tmp_path, 'wb')
    except OSError as error:
        raise diag(error, tmp_path) from None


def _discard_tmp(handle, tmp_path):
    """Временный файл прерванного начала записи: закрыть и удалить — записи по нему не будет."""
    handle.close()
    try:
        os.remove(tmp_path)
    except FileNotFoundError:
        pass


async def write_begin(tmp_path, *, quarantine):
    """Создать каталог при нужде, открыть временный файл → талон. Прерванное ожидание (отмена достройки по дедлайну)
    файл не теряет: поток его откроет, и он будет закрыт и удалён (ТЗ 1.15ж)."""
    handle = await run_blocking_acquire(_open_tmp, tmp_path, release=functools.partial(_discard_tmp, tmp_path=tmp_path),
                                        sanity=step_sanity(STEP_DEADLINE), release_sanity=step_sanity(STEP_DEADLINE))
    return quarantine.issue_talon([handle, tmp_path])


async def write_next(talon, data, *, quarantine):
    """Записать окно; вернуть число байт."""
    if not isinstance(data, bytes):
        raise ActRefusedTypeError(f'block.write.next: данные — bytes, получено {type(data).__name__}')
    handle, _ = quarantine.by_talon(talon)
    return await run_blocking(handle.write, data, sanity=step_sanity(STEP_DEADLINE))


def _finish_write(handle, tmp_path, final_path):
    try:
        handle.flush()
        os.fsync(handle.fileno())
    finally:
        handle.close()
    if final_path is None:
        try:
            os.remove(tmp_path)
        except FileNotFoundError:
            pass
        return None
    os.replace(tmp_path, final_path)
    return None


async def write_finish(talon, final_path, *, quarantine):
    """Закрыть и атомарно заменить временный файл итоговым; `final_path=None` — отменить (временный удалить)."""
    handle, tmp_path = quarantine.revoke_talon(talon)
    return await run_blocking(_finish_write, handle, tmp_path, final_path, sanity=step_sanity(STEP_DEADLINE))


# --- block.warm: окно тела для нагрева ---

async def warm(path, offset, length):
    """Прочитать окно `offset+length` файла (последовательное копирование из свопа в ОЗУ)."""
    for label, value in (('offset', offset), ('length', length)):
        if not isinstance(value, int) or value < 0:
            raise ActRefusedValueError(f'block.warm: {label} — целое ≥ 0, получено {value!r}')
    return await run_blocking(read_window, path, offset, length, sanity=step_sanity(STEP_DEADLINE))


# --- block.link / block.unlink: лок файла-ссылки ---

if sys.platform == 'win32':
    import ctypes

    _GENERIC_READ = 0x80000000
    _FILE_SHARE_READ = 0x00000001
    _OPEN_EXISTING = 3
    _FILE_ATTRIBUTE_NORMAL = 0x80
    _INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    def _lock_file(path, shared_lock):
        """Windows: открыть с разделением «только чтение» — чужая запись и удаление получают отказ ОС."""
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateFileW.restype = ctypes.c_void_p
        handle = kernel32.CreateFileW(ctypes.c_wchar_p(path), _GENERIC_READ, _FILE_SHARE_READ, None,
                                      _OPEN_EXISTING, _FILE_ATTRIBUTE_NORMAL, None)
        if handle == _INVALID_HANDLE_VALUE or handle is None:
            raise OSError(ctypes.get_last_error(), f'не удалось заблокировать файл: {path}')
        return ('win32', handle)

    def _unlock_file(record):
        ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(record[1]))
else:
    import fcntl

    def _lock_file(path, shared_lock):
        """POSIX: разделяемый `flock` по настройке (дескриптор держится всё время жизни блока), иначе ничего."""
        if not shared_lock:
            return None
        fd = os.open(path, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            raise
        return ('posix', fd)

    def _unlock_file(record):
        os.close(record[1])


def link(path, shared_lock, *, quarantine):
    """Взять лок файла-ссылки (Windows — всегда; POSIX — по флагу) → талон либо `None`, если лока нет."""
    record = _lock_file(check_path(path), bool(shared_lock))
    if record is None:
        return None
    return quarantine.issue_talon(record)


def unlink(talon, *, quarantine):
    """Снять лок по талону."""
    _unlock_file(quarantine.revoke_talon(talon))
    return None


# --- block.delete: удалить своп-файл ---

def delete(path):
    """Удалить файл; отсутствие — `False`, не ошибка (уборка идемпотентна)."""
    try:
        os.remove(check_path(path))
    except FileNotFoundError:
        return False
    return True


# --- block.watch.*: наблюдение за файлами ОС ---

def watch_begin(paths, *, quarantine):
    """Создать платформенный наблюдатель за путями → талон."""
    if not isinstance(paths, (tuple, list)):
        raise ActRefusedTypeError('block.watch.begin: пути — кортеж строк')
    watcher = watchers.create(tuple(check_path(p) for p in paths))
    return quarantine.issue_talon(watcher)


def watch_add(talon, path, *, quarantine):
    quarantine.by_talon(talon).add(check_path(path))
    return None


def watch_remove(talon, path, *, quarantine):
    quarantine.by_talon(talon).remove(check_path(path))
    return None


def watch_next(talon, *, quarantine):
    """Накопленные события без ожидания: кортеж путей; `('*',)` — пересканировать всё."""
    return tuple(quarantine.by_talon(talon).drain())


def watch_finish(talon, *, quarantine):
    quarantine.revoke_talon(talon).close()
    return None


def _acts(kernel=None):
    from kernel.acts.builtin.providers import ActSpec
    P = ActArgument('path', kind='path')
    T = ActArgument('talon', kind='talon')

    def spec(name, body, categories, description, arguments=(), sync=SYNC, kind=KIND_BARE):
        return ActSpec(name, body, categories, arguments, sync, description, kind, PRIVATE)
    return (
        spec(act_names.BLOCK_STAT_ACT_NAME, stat, READ, 'отпечаток файла: размер и время изменения (нс)', (P,), SYNC, KIND_ATOMIC),
        spec(act_names.BLOCK_READ_BEGIN_ACT_NAME, read_begin, READ, 'начать чтение диапазона файла окнами → талон',
             (P, ActArgument('offset', kind='int'), ActArgument('length', kind='int'),
              ActArgument('window', kind='int')), ASYNC),
        spec(act_names.BLOCK_READ_NEXT_ACT_NAME, read_next, READ, 'следующее окно или None', (T,), ASYNC),
        spec(act_names.BLOCK_READ_FINISH_ACT_NAME, read_finish, READ, 'закрыть файл чтения', (T,)),
        spec(act_names.BLOCK_WRITE_BEGIN_ACT_NAME, write_begin, WRITE, 'открыть временный своп-файл → талон',
             (ActArgument('tmp_path', kind='path'),), ASYNC),
        spec(act_names.BLOCK_WRITE_NEXT_ACT_NAME, write_next, WRITE, 'записать окно', (T, ActArgument('data', kind='bytes')), ASYNC),
        spec(act_names.BLOCK_WRITE_FINISH_ACT_NAME, write_finish, WRITE, 'закрыть и атомарно заменить временный файл итоговым',
             (T, ActArgument('final_path', kind='path')), ASYNC),
        spec(act_names.BLOCK_WARM_ACT_NAME, warm, READ, 'окно тела для нагрева',
             (P, ActArgument('offset', kind='int'), ActArgument('length', kind='int')), ASYNC),
        spec(act_names.BLOCK_LINK_ACT_NAME, link, READ, 'лок файла-ссылки → талон или None', (P, ActArgument('shared_lock', kind='bool'))),
        spec(act_names.BLOCK_UNLINK_ACT_NAME, unlink, READ, 'снять лок файла-ссылки', (T,)),
        spec(act_names.BLOCK_DELETE_ACT_NAME, delete, WRITE, 'удалить своп-файл (отсутствие — False)', (P,)),
        spec(act_names.BLOCK_WATCH_BEGIN_ACT_NAME, watch_begin, READ, 'наблюдатель изменений файлов → талон',
             (ActArgument('paths', kind='tuple'),)),
        spec(act_names.BLOCK_WATCH_ADD_ACT_NAME, watch_add, READ, 'добавить путь в наблюдение', (T, P)),
        spec(act_names.BLOCK_WATCH_REMOVE_ACT_NAME, watch_remove, READ, 'снять путь с наблюдения', (T, P)),
        spec(act_names.BLOCK_WATCH_NEXT_ACT_NAME, watch_next, READ, 'накопленные события: кортеж путей или (\'*\',)', (T,)),
        spec(act_names.BLOCK_WATCH_FINISH_ACT_NAME, watch_finish, READ, 'остановить наблюдатель', (T,)),
    )


ACTS = _acts
