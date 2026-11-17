# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Маршрутизатор путей — обёртки затеняющих актов семейства `fs.*` и `fs.binary.*` (арх §12).

Обёртка акта — внутренняя среда: контекст действия, функции ядра, ленты; внешнего мира и карантина нет. На каждый путь:
рендер `{{global.*}}` → очистка текстом (`kernel_sanitize_path_atomic`) → ветки по порядку: **(1) лентовые точки**
(операция целиком здесь, над лентой; тело акта не зовётся) → **(2) виртуальные диски** (видимый вызывающему
том: гейты `virtual_drives_only` и `deny_dot_write`, тело затеняющего с адресом тома — FAT32 в разделяемой памяти,
`acts/vdisk.py`) → **(3) реальный путь**: гейты (`virtual_drives_only`,
`[real_fs].deny_real`, `[safety].deny_dot_write` у пишущих) → тело затеняющего (`acts/shadow.py`), которое зовёт
ОРИГИНАЛ ядра целиком — с его обёрткой (защита своп-файлов и файлов под блоками-ссылками цела).

Тело всегда получает перед аргументами акта один аргумент обёртки — `parents`: позицию пути, чьи недостающие папки
создать (запись, дописывание, потоковая запись, путь назначения переноса; настройка `[write].create_parents`), либо
`None` (`parents_of`; ТЗ `TZ_files_one_door.md` §3). Решает обёртка, создаёт тело — папка это внешний мир.

Для вызывающего всё это — один неделимый акт. Путь, который не разобрать (относительный, не строка, «опасный» для
очистки), идёт оригиналу как есть — ядро ответит само. Акты без путей (по талону сессии или потока, перечень носителей)
идут оригиналу без разбора, кроме шагов по меченым талонам модуля (потоки записи лентовых точек — `feed_stream`, обход
и наблюдение томов — `vdisk_watch`). Потоковая запись на лентовой точке — `feed_stream`; сессии и потоковое чтение на
точке и потоки на томе — пока «Operation not supported» (заход 1)."""
import dataclasses

from kernel.acts import names as act_names
from kernel.acts.errors import ActRefusedTypeError
from kernel.render import RULES_PARAMETERS
from modules.files import feed, feed_stream, os_errors, state, vdisk_address, vdisk_watch, vdisks

READ = 'read'
WRITE = 'write'
APPEND = 'append'
INFO = 'info'
LINK_INFO = 'link_info'
EXISTS = 'exists'
DELETE = 'delete'
RENAME = 'rename'
UNSUPPORTED = 'unsupported'
STREAM_WRITE = 'stream_write'
DIR_LIST = 'dir_list'
DIR_CREATE = 'dir_create'
DIR_DELETE = 'dir_delete'
BINARY_READ = 'binary_read'
BINARY_PATCH = 'binary_patch'
BINARY_PROBE = 'binary_probe'
BINARY_HASH = 'binary_hash'
BINARY_SCAN = 'binary_scan'
BINARY_FILLED = 'binary_filled'
TREE_BEGIN = 'tree_begin'
WATCH_BEGIN = 'watch_begin'
PASS = 'pass'

#: Акт → (что делает на лентовой точке, позиции аргументов-путей, меняет ли содержимое). Сессия меняет по режиму.
SPECS = {
    act_names.FS_FILE_READ_ACT_NAME: (READ, (0,), False),
    act_names.FS_FILE_WRITE_ACT_NAME: (WRITE, (0,), True),
    act_names.FS_FILE_APPEND_ACT_NAME: (APPEND, (0,), True),
    act_names.FS_FILE_INFO_ACT_NAME: (INFO, (0,), False),
    act_names.FS_FILE_LINK_INFO_ACT_NAME: (LINK_INFO, (0,), False),
    act_names.FS_FILE_EXISTS_ACT_NAME: (EXISTS, (0,), False),
    act_names.FS_FILE_DELETE_ACT_NAME: (DELETE, (0,), True),
    act_names.FS_FILE_RENAME_ACT_NAME: (RENAME, (0, 1), True),
    act_names.FS_FILE_SESSION_OPEN_ACT_NAME: (UNSUPPORTED, (0,), 'mode'),
    act_names.FS_DIR_LIST_ACT_NAME: (DIR_LIST, (0,), False),
    act_names.FS_DIR_CREATE_ACT_NAME: (DIR_CREATE, (0,), True),
    act_names.FS_DIR_DELETE_ACT_NAME: (DIR_DELETE, (0,), True),
    act_names.FS_BINARY_READ_ACT_NAME: (BINARY_READ, (0,), False),
    # Защищённое чтение маленького файла (акт ядра, 04.11): на настоящем пути — оригиналу ядра; на лентовой точке и
    # виртуальном томе пока не поддержано (там нет дескриптора, который проверять).
    act_names.FS_BINARY_READ_PROTECTED_ACT_NAME: (UNSUPPORTED, (0,), False),
    act_names.FS_BINARY_WRITE_ACT_NAME: (WRITE, (0,), True),
    act_names.FS_BINARY_APPEND_ACT_NAME: (APPEND, (0,), True),
    act_names.FS_BINARY_PATCH_ACT_NAME: (BINARY_PATCH, (0,), True),
    act_names.FS_BINARY_PROBE_ACT_NAME: (BINARY_PROBE, (0,), False),
    act_names.FS_BINARY_HASH_ACT_NAME: (BINARY_HASH, (0,), False),
    act_names.FS_BINARY_SCAN_SIGNATURE_ACT_NAME: (BINARY_SCAN, (0,), False),
    act_names.FS_BINARY_CHECK_FILLED_ACT_NAME: (BINARY_FILLED, (0,), False),
    act_names.FS_BINARY_STREAM_READ_BEGIN_ACT_NAME: (UNSUPPORTED, (0,), False),
    act_names.FS_BINARY_STREAM_WRITE_BEGIN_ACT_NAME: (STREAM_WRITE, (0,), True),
    act_names.FS_TREE_BEGIN_ACT_NAME: (TREE_BEGIN, (0,), False),
    act_names.FS_WATCH_BEGIN_ACT_NAME: (WATCH_BEGIN, (0,), False),
}
#: Шаги по талону обхода и наблюдения: меченый талон тома (`vdisk_watch`) — телу модуля, прочий — оригиналу ядра.
TOKEN_STEPS = {
    act_names.FS_TREE_NEXT_ACT_NAME: 'tree_next', act_names.FS_TREE_FINISH_ACT_NAME: 'tree_finish',
    act_names.FS_WATCH_NEXT_ACT_NAME: 'watch_next', act_names.FS_WATCH_FINISH_ACT_NAME: 'watch_finish',
}
#: Все акты, которые модуль затеняет: домен `fs.*` и семейства обхода и наблюдения (ТЗ `TZ_kernel_fs_watcher`).
FAMILY = act_names.FS_ACT_NAMES + act_names.FS_TREE_ACT_NAMES + act_names.FS_WATCH_ACT_NAMES
#: Акты без путей — оригиналу как есть (талоны сессий и потоков выданы реальному пути, перечень носителей).
PASS_THROUGH = frozenset((
    act_names.FS_FILE_SESSION_READ_ACT_NAME, act_names.FS_FILE_SESSION_WRITE_ACT_NAME,
    act_names.FS_FILE_SESSION_SEEK_ACT_NAME, act_names.FS_FILE_SESSION_TELL_ACT_NAME,
    act_names.FS_FILE_SESSION_TRUNCATE_ACT_NAME, act_names.FS_FILE_SESSION_FLUSH_ACT_NAME,
    act_names.FS_FILE_SESSION_CLOSE_ACT_NAME, act_names.FS_DRIVE_LIST_ACT_NAME,
    act_names.FS_BINARY_STREAM_READ_NEXT_ACT_NAME, act_names.FS_BINARY_STREAM_READ_FINISH_ACT_NAME,
    act_names.FS_BINARY_STREAM_WRITE_NEXT_ACT_NAME, act_names.FS_BINARY_STREAM_WRITE_FINISH_ACT_NAME,
))
#: Шаги потока записи по талону: меченый талон лентовой точки (`feed_stream`) — в обёртке, прочий — оригиналу ядра.
FEED_STREAM_STEPS = frozenset((act_names.FS_BINARY_STREAM_WRITE_NEXT_ACT_NAME,
                               act_names.FS_BINARY_STREAM_WRITE_FINISH_ACT_NAME))
#: Только асинхронные тройки потоков — двойников `_async` у них нет (041_builtin «Классы синхронности»).
ASYNC_ONLY = frozenset((
    act_names.FS_BINARY_STREAM_READ_BEGIN_ACT_NAME, act_names.FS_BINARY_STREAM_READ_NEXT_ACT_NAME,
    act_names.FS_BINARY_STREAM_READ_FINISH_ACT_NAME, act_names.FS_BINARY_STREAM_WRITE_BEGIN_ACT_NAME,
    act_names.FS_BINARY_STREAM_WRITE_NEXT_ACT_NAME, act_names.FS_BINARY_STREAM_WRITE_FINISH_ACT_NAME,
))
#: Операции, создающие файл по пути, → позиция аргумента-пути, чьи недостающие папки создаёт тело (настройка
#: `[write].create_parents`; ТЗ `TZ_files_one_door.md` §3): запись, дописывание, потоковая запись — путь файла;
#: перенос — путь назначения. Копирование идёт записью; `DIR_CREATE` цепочку создаёт и так.
PARENTS = {WRITE: 0, APPEND: 0, STREAM_WRITE: 0, RENAME: 1}
#: Значения по умолчанию необязательных аргументов актов ядра (сигнатуры тел `kernel/acts/builtin/fs`).
DEFAULT_WINDOW_LENGTH = None
DEFAULT_PROBE_COUNT = 512
DEFAULT_HASH = 'sha256'


def shadowed_names():
    """Все акты семейства, которые модуль затеняет: синхронные, их двойники `_async`, асинхронные тройки."""
    out = []
    for name in FAMILY:
        out.append(name)
        if name not in ASYNC_ONLY:
            out.append(act_names.async_twin(name))
    return tuple(out)


def base_name(name):
    """Имя синхронного акта по имени двойника (`fs.file.read_async` → `fs.file.read`)."""
    for base in FAMILY:
        if name == base or (base not in ASYNC_ONLY and name == act_names.async_twin(base)):
            return base
    raise KeyError(name)


# --- разбор пути ---

@dataclasses.dataclass(frozen=True)
class Target:
    """Куда ведёт путь: лентовая точка (`place`), виртуальный том (`volume` и путь внутри `inner`) либо реальный путь
    (`path` — после рендера)."""
    path: object
    clean: str | None
    place: object = None
    volume: object = None
    inner: str | None = None

    @property
    def virtual(self):
        """Путь ведёт на виртуальный носитель — лентовую точку или том в ОЗУ (арх §11: судим по фактическому
        исполнению). Одна правда для утверждения `path.on_virtual` и публичной функции `is_virtual_path`."""
        return self.place is not None or self.volume is not None


def normalize(path):
    """→ (путь после рендера `{{global.*}}`, очищенный POSIX-вид или `None` — разбирать нечего)."""
    if not isinstance(path, str) or not path:
        return path, None
    if '{{' in path:
        rendered = state.CTX.kernel_try_render_text_non_atomic(path, options=RULES_PARAMETERS)
        if rendered is not None:
            path = rendered
    text = path.replace('\\', '/')
    if not state.CTX.kernel_is_absolute_path_atomic(text):    # одно определение с ядром: `C:/…` — тоже абсолютный
        return path, None
    try:
        clean = state.CTX.kernel_sanitize_path_atomic(text)
    except ValueError:                      # опасный путь (`PathSanitizeError`) — пусть ответит ядро
        return path, None
    return path, clean.replace('\\', '/')


def target_of(path):
    rendered, clean = normalize(path)
    if clean is not None:
        place = feed.place_of(clean, path)
        if place is not None:
            return Target(rendered, clean, place)
    hit = vdisks.locate(rendered if clean is None else clean)
    if hit is not None:
        return Target(rendered, clean, volume=hit[0], inner=hit[1])
    if clean is None:
        return Target(rendered, None)
    return Target(rendered, clean)


# --- гейты реального пути ---

def _dot_folder(clean, folder=False):
    parts = clean.rstrip('/').split('/')
    return any(part.startswith('.') and part not in ('.', '..') for part in (parts if folder else parts[:-1]))


def gate_real(target, mutating, folder=False):
    """Отказ в обёртке до тела: «только виртуальные» (скоуп или настройка), запись в служебные папки на точку."""
    if state.VIRTUAL_ONLY.get() is not None or state.SETTINGS.real_fs.deny_real:
        raise os_errors.denied(target.path)
    if mutating and state.SETTINGS.safety.deny_dot_write and target.clean is not None and _dot_folder(target.clean, folder):
        raise os_errors.denied(target.path)


def gate_volume(target, mutating, folder=False):
    """Гейты ветки тома: «только виртуальные» с именем диска пускает только на этот диск; запись в папки на точку."""
    only = state.VIRTUAL_ONLY.get()
    if isinstance(only, str) and vdisks.by_name(only) is not target.volume:
        raise os_errors.denied(target.path)
    if mutating and state.SETTINGS.safety.deny_dot_write and _dot_folder(target.inner.lstrip('/') or '.', folder):
        raise os_errors.denied(target.path)


def _mutating(spec, args):
    mutates = spec[2]
    if mutates == 'mode':
        return len(args) > 1 and args[1] != 'read'
    return mutates


def check_data(data):
    if not isinstance(data, (bytes, bytearray)):
        raise ActRefusedTypeError(f'data must be bytes, got {type(data).__name__}')
    return bytes(data)


# --- лентовая ветка: что делает каждый акт ---

def _arg(args, index, default):
    return args[index] if len(args) > index else default


def _feed_common(operation, targets, args, raise_external_touched):
    """Операции точки без чтения тела — одинаковые у синхронного акта и двойника. → (готово, значение)."""
    place = targets[0].place
    if operation == WRITE:
        return True, feed.write(place, check_data(_arg(args, 1, b'')), bool(_arg(args, 2, True)))
    if operation == INFO:
        return True, feed.info(place)
    if operation == LINK_INFO:
        return True, feed.link_info(place)
    if operation == EXISTS:
        return True, feed.exists(place)
    if operation == DELETE:
        return True, feed.delete(place)
    if operation in (UNSUPPORTED, TREE_BEGIN, WATCH_BEGIN):
        raise os_errors.not_supported(place.path)
    if operation == STREAM_WRITE:
        return True, feed_stream.begin(place, bool(_arg(args, 1, True)))
    if operation == DIR_LIST:
        return True, feed.entries(place, raise_external_touched)
    if operation == DIR_CREATE:
        return True, feed.mkdir(place, bool(_arg(args, 1, True)))
    if operation == DIR_DELETE:
        return True, feed.rmdir(place)
    return False, None


def _touched(found, raise_external_touched):
    if feed.foreign_origin(found):
        raise_external_touched()


def feed_sync(operation, targets, args, raise_external_touched):
    done, value = _feed_common(operation, targets, args, raise_external_touched)
    if done:
        return value
    if operation == RENAME:
        return _rename_sync(targets)
    place = targets[0].place
    if operation == APPEND:
        data = check_data(_arg(args, 1, b''))
        for _attempt in range(feed.retries()):
            found = feed.find_in_feed(feed.activity_of(place), place.name, place.path) if place.name else None
            if found is None:
                return feed.write(place, data, True)
            feed.writable(place)
            feed.check_edit_size(found, place.path, len(data))
            if feed.replace_body(place, found, feed.read_sync(found, place.path) + data):
                return len(data)
        raise os_errors.again(place.path)
    found = feed.require(place)
    _touched(found, raise_external_touched)
    if operation == READ:
        return feed.read_sync(found, place.path)
    if operation == BINARY_READ:
        return feed.read_sync(found, place.path, _arg(args, 1, 0), _arg(args, 2, DEFAULT_WINDOW_LENGTH))
    if operation == BINARY_PROBE:
        return feed.read_sync(found, place.path, 0, _arg(args, 1, DEFAULT_PROBE_COUNT))
    if operation == BINARY_PATCH:
        feed.writable(place)
        for _attempt in range(feed.retries()):
            if _patch(place, found, _arg(args, 1, 0), check_data(_arg(args, 2, b'')), feed.read_sync(found, place.path)):
                return len(check_data(_arg(args, 2, b'')))
            found = feed.require(place)
        raise os_errors.again(place.path)
    if operation == BINARY_HASH:
        digest = feed.new_hash(_arg(args, 1, DEFAULT_HASH), place.path)
        for offset, size in feed.windows(found):
            digest.update(feed.read_sync(found, place.path, offset, size))
        return digest.hexdigest()
    if operation == BINARY_SCAN:
        feed.check_edit_size(found, place.path)
        return _scan(args, feed.read_sync(found, place.path), place.path)
    if operation == BINARY_FILLED:
        value = _byte_value(args, place.path)
        return all(_filled(feed.read_sync(found, place.path, offset, size), value) for offset, size in feed.windows(found))
    raise os_errors.not_supported(place.path)


async def feed_async(operation, targets, args, raise_external_touched):
    done, value = _feed_common(operation, targets, args, raise_external_touched)
    if done:
        return value
    if operation == RENAME:
        return await _rename_async(targets)
    place = targets[0].place
    if operation == APPEND:
        data = check_data(_arg(args, 1, b''))
        for _attempt in range(feed.retries()):
            found = feed.find_in_feed(feed.activity_of(place), place.name, place.path) if place.name else None
            if found is None:
                return feed.write(place, data, True)
            feed.writable(place)
            feed.check_edit_size(found, place.path, len(data))
            if feed.replace_body(place, found, await feed.read_async(found, place.path) + data):
                return len(data)
        raise os_errors.again(place.path)
    found = feed.require(place)
    _touched(found, raise_external_touched)
    if operation == READ:
        return await feed.read_async(found, place.path)
    if operation == BINARY_READ:
        return await feed.read_async(found, place.path, _arg(args, 1, 0), _arg(args, 2, DEFAULT_WINDOW_LENGTH))
    if operation == BINARY_PROBE:
        return await feed.read_async(found, place.path, 0, _arg(args, 1, DEFAULT_PROBE_COUNT))
    if operation == BINARY_PATCH:
        feed.writable(place)
        for _attempt in range(feed.retries()):
            if _patch(place, found, _arg(args, 1, 0), check_data(_arg(args, 2, b'')),
                      await feed.read_async(found, place.path)):
                return len(check_data(_arg(args, 2, b'')))
            found = feed.require(place)
        raise os_errors.again(place.path)
    if operation == BINARY_HASH:
        digest = feed.new_hash(_arg(args, 1, DEFAULT_HASH), place.path)
        for offset, size in feed.windows(found):
            digest.update(await feed.read_async(found, place.path, offset, size))
        return digest.hexdigest()
    if operation == BINARY_SCAN:
        feed.check_edit_size(found, place.path)
        return _scan(args, await feed.read_async(found, place.path), place.path)
    if operation == BINARY_FILLED:
        value = _byte_value(args, place.path)
        for offset, size in feed.windows(found):
            if not _filled(await feed.read_async(found, place.path, offset, size), value):
                return False
        return True
    raise os_errors.not_supported(place.path)


def _patch(place, found, offset, data, old):
    """Замена диапазона: как `r+b` + `seek` + `write` — дальше конца файл дополняется нулями. → удалось ли (файл
    под нами не поменяли)."""
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
        raise os_errors.invalid(place.path)
    if offset + len(data) > state.SETTINGS.feed_io.max_edit_bytes:
        raise os_errors.too_large(place.path)
    body = bytearray(old)
    if offset > len(body):
        body.extend(bytes(offset - len(body)))
    body[offset:offset + len(data)] = data
    return feed.replace_body(place, found, bytes(body))


def _scan(args, data, path):
    signature = check_data(_arg(args, 1, b''))
    max_hits = _arg(args, 2, 1)
    forward = bool(_arg(args, 3, True))
    start = _arg(args, 4, None)
    mask = _arg(args, 5, None)
    if not signature or not isinstance(max_hits, int) or max_hits < 1:
        raise os_errors.invalid(path)
    if mask is not None and (not isinstance(mask, (bytes, bytearray)) or len(mask) != len(signature)):
        raise os_errors.invalid(path)
    if start is not None and (not isinstance(start, int) or isinstance(start, bool) or start < 0):
        raise os_errors.invalid(path)
    return feed.scan(data, signature, max_hits, forward, start, mask)


def _byte_value(args, path):
    value = _arg(args, 1, 0)
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 255:
        raise os_errors.invalid(path)
    return value


def _filled(window, value):
    return window.count(value) == len(window)


def _rename_prepare(targets):
    source, target = targets[0].place, targets[1].place
    found = feed.check_rename(source, target)
    if feed.name_matches(found.chunk, target.name):
        return source, target, found, True
    return source, target, found, False                  # тело не читается: потолок правки не нужен


def _rename_sync(targets):
    for _attempt in range(feed.retries()):
        source, target, found, same = _rename_prepare(targets)
        if same:
            return feed.rename_meta_only(source, target, found)
        if feed.rename_copy(source, target, found):
            return None
    raise os_errors.again(targets[0].place.path)


async def _rename_async(targets):
    for _attempt in range(feed.retries()):
        source, target, found, same = _rename_prepare(targets)
        if same:
            return feed.rename_meta_only(source, target, found)
        if feed.rename_copy(source, target, found):
            return None
    raise os_errors.again(targets[0].place.path)


# --- обёртки ---

def parents_of(spec, args, targets):
    """Политика (внутренняя среда, мир не трогает): позиция аргумента-пути, чьи недостающие папки тело создаст
    перед операцией, либо `None`. Неразобранный путь (относительный, «опасный») идёт оригиналу как есть — папок под
    него не создаём: ответит ядро."""
    position = PARENTS.get(spec[0])
    if position is None or position >= len(args) or not state.SETTINGS.write.create_parents:
        return None
    target = targets[spec[1].index(position)]
    if target.clean is None and target.volume is None:
        return None
    return position


def _route(spec, args):
    """Цели путей акта и решение: (ветка, цели, аргументы для тела). Ветки: `feed`, `real`, `mixed`."""
    targets = []
    new_args = list(args)
    for position in spec[1]:
        if position >= len(args):
            continue
        target = target_of(args[position])
        targets.append(target)
        new_args[position] = target.path
    feeds = [target for target in targets if target.place is not None]
    volumes = [target for target in targets if target.volume is not None]
    if volumes:
        if len(volumes) != len(targets) or len({target.volume.mount for target in volumes}) != 1:
            return 'mixed', targets, tuple(new_args)
        return 'vdisk', targets, tuple(new_args)
    if not feeds:
        return 'real', targets, tuple(new_args)
    if len(feeds) != len(targets):
        return 'mixed', targets, tuple(new_args)
    return 'feed', targets, tuple(new_args)


def _shown(error, targets):
    """Ошибка тела тома — с путём, как его написал вызывающий (тело знает только путь внутри тома)."""
    if isinstance(error, OSError) and error.errno is not None:
        shown = type(error)(error.errno, error.strerror, targets[0].path)
        return shown
    return error


def _volume_call(call_body, spec, args, targets):
    try:
        value = call_body(parents_of(spec, args, targets), *_volume_args(spec, args, targets))
    except OSError as error:
        raise _shown(error, targets) from None
    return _volume_done(spec[0], args, targets, value)


async def _volume_call_async(call_body, spec, args, targets):
    try:
        value = await call_body(parents_of(spec, args, targets), *_volume_args(spec, args, targets))
    except OSError as error:
        raise _shown(error, targets) from None
    return _volume_done(spec[0], args, targets, value)


def _volume_done(operation, args, targets, value):
    """После тела тома: талоны обхода и наблюдения — метить (шаги по ним придут сюда); изменение — записки
    наблюдениям тома (`vdisk_watch`)."""
    if operation == TREE_BEGIN:
        return vdisk_watch.marked(vdisk_watch.TREE_MARK, value)
    if operation == WATCH_BEGIN:
        return vdisk_watch.register(value, targets[0].volume, targets[0].inner, bool(_arg(args, 1, False)))
    vdisk_watch.note(operation, targets)
    return value


def _step_args(base, args):
    """Шаг по меченому талону → аргументы тела (адрес тома с талоном; у `watch.next` — записки и «сверь поколение»)
    либо `None` — талон не наш, шаг идёт оригиналу ядра."""
    hit = vdisk_watch.unmark(args[0]) if args else None
    if hit is None:
        return None
    operation = TOKEN_STEPS[base]
    mark, talon = hit
    if mark == vdisk_watch.TREE_MARK:
        return (vdisk_address.encode(operation, '', talon),), None
    watch = vdisk_watch.lookup(args[0])
    if watch is None:
        raise os_errors.invalid(None)
    if operation == 'watch_finish':
        vdisk_watch.forget(args[0])
        return (vdisk_address.encode(operation, watch.volume.library, talon),), None
    notes = tuple(watch.notes.drain())
    return (vdisk_address.encode(operation, watch.volume.library, talon), notes, vdisk_watch.check_due(watch)), watch


def _volume_args(spec, args, targets):
    """Аргументы тела для ветки тома: пути → адреса тома (`vdisk_address`) с операцией акта; гейты тома."""
    operation = spec[0]
    if operation in (UNSUPPORTED, STREAM_WRITE):
        raise os_errors.not_supported(args[0])        # потоков на томе пока нет (заход 1)
    new_args = list(args)
    for position, target in zip(spec[1], targets):
        new_args[position] = vdisk_address.encode(operation, target.volume.library, target.inner)
    if operation == WATCH_BEGIN:
        new_args = [new_args[0], bool(_arg(args, 1, False)), targets[0].volume.remote]
    return tuple(new_args)


def _parent_of_points(operation, targets):
    """Реальная папка, в которой лежат точки (`/mnt`): листинг дополняется точками, отсутствие на диске не ошибка."""
    if operation not in (DIR_LIST, INFO, EXISTS, LINK_INFO) or not targets or targets[0].clean is None:
        return None
    clean = targets[0].clean
    return clean if feed.is_point_parent(clean) else None


def _merge_parent(operation, parent, real_value, missing):
    from kernel.acts.results import DirEntry, LINK_KIND_DIR, LinkInfo
    if operation == DIR_LIST:
        listed = [] if missing else list(real_value)
        names = {entry.name for entry in listed}
        for name in feed.child_points(parent):
            if name not in names:
                listed.append(DirEntry(name, True, False, 0))
        return listed
    if not missing:
        return real_value
    if operation == INFO:
        return feed.parent_dir_info()
    if operation == EXISTS:
        return True
    return LinkInfo(LINK_KIND_DIR, 1)


def _feed_stream_step(base, args):
    """Шаг потока записи лентовой точки по меченому талону — целиком здесь, тело не зовётся (арх §12)."""
    if base == act_names.FS_BINARY_STREAM_WRITE_NEXT_ACT_NAME:
        return feed_stream.next_piece(args[0], check_data(_arg(args, 1, b'')))
    return feed_stream.finish(args[0])


def _gate_pass(base):
    """Акты по талону (сессия, поток) — к реальному носителю: под «только виртуальные» — отказ; перечень носителей
    отвечает всегда (виртуальные тома в нём появятся заходом 3)."""
    if base != act_names.FS_DRIVE_LIST_ACT_NAME and (state.VIRTUAL_ONLY.get() is not None
                                                    or state.SETTINGS.real_fs.deny_real):
        raise os_errors.denied(None)


def _gates(spec, args, targets, *, folder=False):
    for target in targets:
        gate = gate_volume if target.volume is not None else gate_real
        gate(target, _mutating(spec, args), folder or spec[0] in (DIR_CREATE, DIR_DELETE))


def _rename_needs_kind(spec, targets):
    return (spec[0] == RENAME and state.SETTINGS.safety.deny_dot_write and
            any((target.clean or '').rstrip('/').rsplit('/', 1)[-1].startswith('.') for target in targets))


def make_wrapper(name):
    """Обёртка затеняющего акта `name`: синхронная у синхронного акта, асинхронная у двойника и троек."""
    base = base_name(name)
    asynchronous = name != base or base in ASYNC_ONLY
    if base in TOKEN_STEPS:
        if asynchronous:
            async def stepping_async(*args, call_body, raise_external_touched):
                step = _step_args(base, args)
                if step is None:
                    _gate_pass(base)
                    return await call_body(None, *args)
                body_args, watch = step
                value = await call_body(None, *body_args)
                return vdisk_watch.shown(watch, value) if watch is not None else value
            return stepping_async

        def stepping(*args, call_body, raise_external_touched):
            step = _step_args(base, args)
            if step is None:
                _gate_pass(base)
                return call_body(None, *args)
            body_args, watch = step
            value = call_body(None, *body_args)
            return vdisk_watch.shown(watch, value) if watch is not None else value
        return stepping
    if base in PASS_THROUGH:
        if asynchronous:
            async def passing_async(*args, call_body, raise_external_touched):
                if base in FEED_STREAM_STEPS and args and feed_stream.is_marked(args[0]):
                    return _feed_stream_step(base, args)
                _gate_pass(base)
                return await call_body(None, *args)
            return passing_async

        def passing(*args, call_body, raise_external_touched):
            _gate_pass(base)
            return call_body(None, *args)
        return passing
    spec = SPECS[base]
    operation = spec[0]

    if asynchronous:
        async def wrapper_async(*args, call_body, raise_external_touched):
            branch, targets, body_args = _route(spec, args)
            if branch == 'feed':
                return await feed_async(operation, targets, args, raise_external_touched)
            if branch == 'mixed':
                raise os_errors.cross_device(args[0], args[1])
            _gates(spec, args, targets)
            if _rename_needs_kind(spec, targets):
                info_act = state.CTX.kernel_get_act_atomic(act_names.async_twin(act_names.FS_FILE_INFO_ACT_NAME))
                found = (await info_act.run_async(targets[0].path)).value
                _gates(spec, args, targets, folder=found.is_dir)
            if branch == 'vdisk':
                return await _volume_call_async(call_body, spec, args, targets)
            parent = _parent_of_points(operation, targets)
            if parent is None:
                return await call_body(parents_of(spec, args, targets), *body_args)
            try:
                value = await call_body(None, *body_args)
            except FileNotFoundError:
                return _merge_parent(operation, parent, None, True)
            return _merge_parent(operation, parent, value, (operation == EXISTS and value is False)
                                 or (operation == LINK_INFO and value is None))
        return wrapper_async

    def wrapper(*args, call_body, raise_external_touched):
        branch, targets, body_args = _route(spec, args)
        if branch == 'feed':
            return feed_sync(operation, targets, args, raise_external_touched)
        if branch == 'mixed':
            raise os_errors.cross_device(args[0], args[1])
        _gates(spec, args, targets)
        if _rename_needs_kind(spec, targets):
            found = state.CTX.kernel_get_act_atomic(act_names.FS_FILE_INFO_ACT_NAME).run(targets[0].path).value
            _gates(spec, args, targets, folder=found.is_dir)
        if branch == 'vdisk':
            return _volume_call(call_body, spec, args, targets)
        parent = _parent_of_points(operation, targets)
        if parent is None:
            return call_body(parents_of(spec, args, targets), *body_args)
        try:
            value = call_body(None, *body_args)
        except FileNotFoundError:
            return _merge_parent(operation, parent, None, True)
        return _merge_parent(operation, parent, value, (operation == EXISTS and value is False)
                             or (operation == LINK_INFO and value is None))
    return wrapper
