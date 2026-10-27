# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Домен `protected.*` — приватные акты ядра для файлов защищённых настроек модулей (ТЗ
`TZ_kernel_protected_settings` §2.4, решения архитектора 26.10; по образцу `block.*` у свопа).

Регистрирует ядро с порога, видимость `private`: модулю их не найти, не позвать, не затенить — файлы хранилища
другим путём, кроме этого контура, не меняются (публичные `fs.*` на них отказывают). Голые; у каждого синхронного —
асинхронный близнец `_async` (блокирующий шаг в пуле слоя с дедлайном). Тела о шифрах и словарях не знают: граница —
байты и пути. Единственное место ядра (вместе с `fs`, `block`, `sys`), где `open`/`os` легальны.

Запись — одним актом `protected.commit`: новая версия ложится во временный файл и сбрасывается на диск (`os.fsync`);
поколения сдвигаются копированием (каждая копия — тоже через временный файл и подмену), поэтому у читателя ни на миг
не пропадает текущая версия; затем временный файл подменяет текущую (`os.replace` — атомарно), сбрасывается папка.
Обрыв на любом шаге оставляет текущую версию целой: либо старой, либо новой. Временные файлы кончаются на `.tmp` —
сверка целостности модуля их не читает."""
import functools
import os

from kernel.acts import names as act_names
from kernel.acts.builtin._shared import check_bytes, check_path, diag, step_sanity
from kernel.acts.builtin.protected import keystore
from kernel.acts.errors import ActRefusedValueError
from kernel.acts.model import KIND_BARE, PRIVATE, SYNC, ASYNC, ActArgument
from sync.shared_memory import FileRangeMutex, LockFile
from sync.threads import run_blocking

READ = ('filesystem', 'local')
#: Хранилища ключей ОС: учётная запись пользователя и её службы (DPAPI, связка ключей, Secret Service по шине).
KEYSTORE = ('system', 'local')
WRITE = ('filesystem', 'local', 'irreversible')
#: Дедлайн одного блокирующего шага в пуле: 60 с — на порядки больше записи файла хранилища (его предел — единицы
#: мегабайт) даже на медленном диске; вечного ожидания не существует.
STEP_DEADLINE = 60.0
TMP_SUFFIX = '.tmp'
#: Права файла главного ключа на POSIX: только владельцу.
KEY_MODE = 0o600
#: Уровень замка записи хранилища в иерархии слоя: ниже `KernelLock` (0). Замок берут только вне замка ядра (двери
#: хранилища — неатомарные и асинхронные), а под ним зовут акты, оповещения и случайность ядра — всё это внутренние
#: замки; внешний — меньший уровень (арх 006 «иерархия захвата»).
LEVEL_PROTECTED_WRITE = -1


def _read_or_none(path):
    try:
        with open(path, 'rb') as handle:
            return handle.read()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise diag(error, path) from None


def _write_synced(path, data, mode=0o666):
    """Записать `data` в `path` целиком и сбросить на диск; файл создаётся с правами `mode` (с учётом umask)."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, 'O_BINARY', 0), mode)
    try:
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            view = view[written:]
        os.fsync(fd)
    finally:
        os.close(fd)


def _sync_folder(folder):
    """Сбросить запись каталога (подмену имени) на диск, где ОС это умеет (POSIX); Windows — нечего сбрасывать."""
    if os.name != 'posix':
        return
    fd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _replace_synced(path, data, mode=0o666):
    """Атомарно положить `data` в `path`: временный файл рядом, сброс, подмена."""
    tmp = path + TMP_SUFFIX
    _write_synced(tmp, data, mode)
    os.replace(tmp, path)


def _generation(path, n):
    return f'{path}.{n}'


def _generations_on_disk(path):
    """Номера поколений `path.<n>`, лежащих в папке (по имени, без чтения)."""
    folder, name = os.path.split(path)
    prefix = name + '.'
    try:
        entries = os.listdir(folder)
    except FileNotFoundError:
        return ()
    numbers = []
    for entry in entries:
        tail = entry[len(prefix):] if entry.startswith(prefix) else ''
        if tail.isdigit() and tail.isascii() and not tail.startswith('0'):
            numbers.append(int(tail))
    return tuple(sorted(numbers))


def _check_generation(n):
    if not isinstance(n, int) or isinstance(n, bool) or n < 1:
        raise ActRefusedValueError(f'номер поколения — целое ≥ 1, получено {n!r}')
    return n


# --- чтение ---

def read(path):
    """Байты текущей версии или `None` — файла нет."""
    return _read_or_none(check_path(path))


def read_generation(path, n):
    """Байты поколения `n` (1 — самое свежее) или `None` — его нет."""
    return _read_or_none(_generation(check_path(path), _check_generation(n)))


# --- запись ---

def commit(path, data, generations):
    """Положить новую версию: временный файл со сбросом, сдвиг `generations` прошлых версий копированием, подмена
    текущей, сброс папки. Лишние поколения сверх `generations` удаляются. Возврат — длина записанного."""
    path = check_path(path)
    check_bytes(data)
    if not isinstance(generations, int) or isinstance(generations, bool) or generations < 0:
        raise ActRefusedValueError(f'число поколений — целое ≥ 0, получено {generations!r}')
    try:
        tmp = path + TMP_SUFFIX
        _write_synced(tmp, data)
        for n in _generations_on_disk(path):
            if n > generations:
                os.remove(_generation(path, n))
        for n in range(generations - 1, 0, -1):
            older = _read_or_none(_generation(path, n))
            if older is not None:
                _replace_synced(_generation(path, n + 1), older)
        if generations:
            current = _read_or_none(path)
            if current is not None:
                _replace_synced(_generation(path, 1), current)
        os.replace(tmp, path)
        _sync_folder(os.path.dirname(path))
    except OSError as error:
        raise diag(error, path) from None
    return len(data)


def reset(path):
    """Удалить текущую версию, все поколения и временный файл → было ли что удалять."""
    path = check_path(path)
    removed = False
    try:
        for target in (path, path + TMP_SUFFIX) + tuple(_generation(path, n) for n in _generations_on_disk(path)):
            try:
                os.remove(target)
                removed = True
            except FileNotFoundError:
                pass                                     # уборка идемпотентна: нет файла — нечего удалять
        if removed:
            _sync_folder(os.path.dirname(path))
    except OSError as error:
        raise diag(error, path) from None
    return removed


# --- файл главного ключа ---

def key_read(path):
    """Байты файла главного ключа или `None` — файла нет."""
    return _read_or_none(check_path(path))


def key_write(path, data):
    """Атомарно записать файл главного ключа; на POSIX — права только владельцу."""
    path = check_path(path)
    check_bytes(data)
    try:
        _replace_synced(path, data, KEY_MODE)
        if os.name == 'posix':
            os.chmod(path, KEY_MODE)                     # файл уже был с другими правами — привести к 0600
        _sync_folder(os.path.dirname(path))
    except OSError as error:
        raise diag(error, path) from None
    return len(data)


# --- замок записи: межпроцессный файловый замок под талоном (ОС отпускает его при смерти держателя) ---

def lock(path, deadline_sec):
    """Взять замок записи по файлу замков `path` (байт 0), ждать не дольше `deadline_sec` → талон. Отпустить —
    `protected.unlock` тем же потоком."""
    path = check_path(path)
    if not isinstance(deadline_sec, (int, float)) or isinstance(deadline_sec, bool) or deadline_sec <= 0:
        raise ActRefusedValueError(f'срок ожидания замка — положительные секунды, получено {deadline_sec!r}')
    lock_file = LockFile.open(path, create=True)
    mutex = FileRangeMutex(lock_file, 0, name=f'protected:{path}', level=LEVEL_PROTECTED_WRITE)
    try:
        mutex.acquire(step_sanity(float(deadline_sec)))
    except BaseException:
        lock_file.close()
        raise
    return [lock_file, mutex]


def unlock(talon, *, quarantine):
    lock_file, mutex = quarantine.revoke_talon(talon)
    try:
        mutex.release()
    finally:
        lock_file.close()
    return None


def lock_talon(path, deadline_sec, *, quarantine):
    return quarantine.issue_talon(lock(path, deadline_sec))


# --- асинхронные близнецы: тот же шаг в пуле слоя с дедлайном ---

async def read_async(path):
    return await run_blocking(read, path, sanity=step_sanity(STEP_DEADLINE))


async def read_generation_async(path, n):
    return await run_blocking(read_generation, path, n, sanity=step_sanity(STEP_DEADLINE))


async def commit_async(path, data, generations):
    return await run_blocking(commit, path, data, generations, sanity=step_sanity(STEP_DEADLINE))


async def reset_async(path):
    return await run_blocking(reset, path, sanity=step_sanity(STEP_DEADLINE))


async def key_read_async(path):
    return await run_blocking(key_read, path, sanity=step_sanity(STEP_DEADLINE))


async def key_write_async(path, data):
    return await run_blocking(key_write, path, data, sanity=step_sanity(STEP_DEADLINE))


def _acts(kernel=None):
    from kernel.acts.builtin.providers import ActSpec
    P = ActArgument('path', kind='path')
    D = ActArgument('data', kind='bytes')
    N = ActArgument('n', kind='int')
    G = ActArgument('generations', kind='int')

    def pair(name, sync_body, async_body, categories, description, arguments):
        return (ActSpec(name, sync_body, categories, arguments, SYNC, description, KIND_BARE, PRIVATE),
                ActSpec(f'{name}_async', async_body, categories, arguments, ASYNC, description, KIND_BARE, PRIVATE))
    return (
        pair(act_names.PROTECTED_READ_ACT_NAME, read, read_async, READ, 'текущая версия или None', (P,))
        + pair(act_names.PROTECTED_READ_GENERATION_ACT_NAME, read_generation, read_generation_async, READ,
               'поколение n (1 — свежее) или None', (P, N))
        + pair(act_names.PROTECTED_COMMIT_ACT_NAME, commit, commit_async, WRITE,
               'новая версия: временный файл, сброс, поколения, подмена', (P, D, G))
        + pair(act_names.PROTECTED_RESET_ACT_NAME, reset, reset_async, WRITE,
               'удалить текущую версию и поколения (было ли что удалять)', (P,))
        + pair(act_names.PROTECTED_KEY_READ_ACT_NAME, key_read, key_read_async, READ, 'файл главного ключа или None',
               (P,))
        + pair(act_names.PROTECTED_KEY_WRITE_ACT_NAME, key_write, key_write_async, WRITE,
               'атомарно записать файл главного ключа (POSIX — 0600)', (P, D))
        + (ActSpec(act_names.PROTECTED_LOCK_ACT_NAME, lock_talon, READ,
                   (P, ActArgument('deadline_sec', kind='number')), SYNC, 'взять замок записи хранилища → талон',
                   KIND_BARE, PRIVATE),
           ActSpec(act_names.PROTECTED_UNLOCK_ACT_NAME, unlock, READ, (ActArgument('talon', kind='talon'),), SYNC,
                   'отпустить замок записи по талону', KIND_BARE, PRIVATE))
        + _keystore_acts(ActSpec)
    )


def _keystore_acts(ActSpec):
    D = ActArgument('data', kind='bytes')
    S = ActArgument('service', kind='str')
    A = ActArgument('account', kind='str')
    ATTRIBUTES = ActArgument('attributes', kind='dict')

    def spec(name, body, categories, description, arguments):
        return ActSpec(name, body, categories, arguments, SYNC, description, KIND_BARE, PRIVATE)
    return (
        spec(act_names.PROTECTED_DPAPI_PROTECT_ACT_NAME, keystore.dpapi_protect, KEYSTORE,
             'Windows: обернуть байты защитой учётной записи (DPAPI) → блоб', (D,)),
        spec(act_names.PROTECTED_DPAPI_UNPROTECT_ACT_NAME, keystore.dpapi_unprotect, KEYSTORE,
             'Windows: раскрыть блоб DPAPI → байты', (D,)),
        spec(act_names.PROTECTED_KEYCHAIN_STORE_ACT_NAME, keystore.keychain_store, KEYSTORE,
             'macOS: положить байты в связку ключей пользователя', (S, A, D)),
        spec(act_names.PROTECTED_KEYCHAIN_LOAD_ACT_NAME, keystore.keychain_load, KEYSTORE,
             'macOS: байты из связки ключей или None', (S, A)),
        spec(act_names.PROTECTED_KEYCHAIN_REMOVE_ACT_NAME, keystore.keychain_remove, KEYSTORE,
             'macOS: удалить элемент связки (был ли)', (S, A)),
        spec(act_names.PROTECTED_SECRET_SERVICE_STORE_ACT_NAME, keystore.secret_service_store, KEYSTORE,
             'Linux: положить байты в Secret Service', (ActArgument('label', kind='str'), ATTRIBUTES, D)),
        spec(act_names.PROTECTED_SECRET_SERVICE_LOAD_ACT_NAME, keystore.secret_service_load, KEYSTORE,
             'Linux: байты из Secret Service по атрибутам или None', (ATTRIBUTES,)),
        spec(act_names.PROTECTED_SECRET_SERVICE_REMOVE_ACT_NAME, keystore.secret_service_remove, KEYSTORE,
             'Linux: удалить элементы Secret Service по атрибутам (было ли)', (ATTRIBUTES,)),
    )


ACTS = _acts
