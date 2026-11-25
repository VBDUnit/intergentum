# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дерево файлов в кадрах снимков — кормление модели (письмо сессии gui 27.10, решение архитектора 27.10).

**Корни.** Рабочая папка `{{global.working_dir}}` и публичные диски — глобальные видимые тома этого процесса (свои и
подключения к дискам головного). Приватные диски агентов в дерево не входят. Сверка корней (`reconcile`) — когда
загрузились все модули, после смены рабочей папки (`set_working_directory_pf`), после рождения, смены видимости и
сноса глобального тома (`vdisks.py`, `vdisk_shared.py`) и после загрузки снимка: лишний корень — наблюдатель закрыт,
корень удалён из модели; новый — корень в модели, наблюдатель ФС ядра (`kernel_create_fs_watcher_atomic`, рекурсивный)
и обход.

**Обход** — `fs.tree.*` пачками (асинхронные двойники, вне замков ядра), затем состав каждой папки сверяется с моделью
(`TreeModel.sync_children`): id существующих путей сохраняются, лишнее удаляется. Так же — пересканирование по событию
`rescan` (очередь ОС переполнилась) и после загрузки снимка (реальная ФС главнее записанного дерева).

**Событие наблюдателя** значит «пойди посмотри на путь»: путь проверяется актом `fs.file.info` сейчас; есть — запись
появляется или обновляется (новая папка — ещё и обход её содержимого: папку могли перенести внутрь целиком), нет —
удаляется. Переименование внутри наблюдаемого — перенос записи с тем же id. Родителя в модели нет — обход ближайшей
известной папки. Поэтому порядок событий и обходов не важен: каждый шаг ставит в модель то, что на диске сейчас.

**Очередь работ.** События, обходы и сверка корней идут по одному (`state.TREE_JOBS`, асинхронный замок слоя): обход
и событие по тому же месту не перемешиваются. Пауза мира наблюдение не останавливает — внешний мир не паузится.

**Работа живёт не дольше своей модели.** Корень знает модель, в которой лежат его записи (`Root.tree`). Каждый акт
работы идёт через `_run`: до ожидания и после него — проверка, что модель корня всё ещё живая модель модуля и дерево
живёт (`_current`). Выгрузка модуля (`state.reset()` — модели нет) или новая модель (повторный `init` того же
питонского модуля) за время ожидания акта — работа кончается `_Stopped` и ловится на своей верхушке (событие, обход
после загрузки снимка, сверка корней): ни прежняя модель, ни контекст выгруженного модуля, ни чужая модель после
ожидания не трогаются. Наблюдатель ядра, закрытый выгрузкой, новых событий не доставляет, но уже начатый вызов
обработчика доходит до конца — поэтому проверка после каждого ожидания, а не только на входе.

Пути событий для корня-тома — в виде тома (`Ъ:/папка`, `/vol1/папка`, разделитель `/`), для рабочей папки — пути ОС."""
import os
import tomllib

from kernel.acts import names as act_names
from kernel.file_watch.watcher import MODE_STARTING
from modules.files import state, tree_model, vdisks
from sync.async_floor import AsyncManualResetEvent

DIR_LIST = act_names.async_twin(act_names.FS_DIR_LIST_ACT_NAME)
FILE_READ = act_names.async_twin(act_names.FS_FILE_READ_ACT_NAME)
BINARY_READ = act_names.async_twin(act_names.FS_BINARY_READ_ACT_NAME)
FILE_INFO = act_names.async_twin(act_names.FS_FILE_INFO_ACT_NAME)
#: Ключ корня рабочей папки в `state.TREE_ROOTS`; корни дисков — по точке монтирования.
WORKDIR_KEY = ':working_dir'
#: Платформы (`state.PLATFORM`), где имена файлов по умолчанию без различения регистра.
FOLD_CASE_PLATFORMS = frozenset(('win32', 'darwin'))
RESCAN = 'rescan'
RENAMED = 'renamed'
#: Ожидание начала наблюдения перед первым обходом корня: квант и их число (до ~10 с).
WATCH_START_QUANTUM = 0.05
WATCH_START_QUANTA = 200
#: Описание папки (письмо сессии gui 30.10): имя файла, потолок его размера и размера значка; сигнатура PNG.
DESCRIPTOR = '.folder.toml'
DESCRIPTOR_MAX = 16 * 1024
ICON_MAX = 64 * 1024
PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'


class Root:
    """Корень дерева: ключ, модель, в которой лежат его записи, id в ней, путь для актов и наблюдателя, наблюдатель."""
    __slots__ = ('key', 'tree', 'node', 'path', 'watcher')

    def __init__(self, key, tree, node, path):
        self.key = key
        self.tree = tree
        self.node = node
        self.path = path
        self.watcher = None


class _Stopped(Exception):
    """Работа дерева пережила свою модель (модуль выгружен или модель новая): трогать ей больше нечего. Ловится только
    на верхушке работы (`on_change`, `reconcile`, `rescan_all`)."""


class _Handler:
    """Обработчик `on_change` наблюдателя одного корня (ядро зовёт `await handler(change)`)."""
    __slots__ = ('key',)

    def __init__(self, key):
        self.key = key

    async def __call__(self, change):
        await on_change(self.key, change)


def _act(name):
    return state.CTX.kernel_get_act_atomic(name)


def _current(root):
    """Модель корня — живая модель модуля, и дерево живёт: работе над корнем есть что трогать."""
    return state.TREE is root.tree and running()


def _check(root):
    if root is None:                            # разовое чтение описания тулом, без модели дерева
        return
    if not _current(root):
        raise _Stopped(f'tree job for root {root.key!r} outlived its model (module unloaded or model replaced)')


async def _run(root, name, *args):
    """Акт работы дерева над корнем → значение. Модель проверяется до ожидания (контекст модуля жив — акт есть у
    кого спросить) и после него — и при ответе мира `OSError` тоже: вызывающий его ловит и пошёл бы в модель."""
    _check(root)
    try:
        outcome = await _act(name).run_async(*args)
    except OSError:
        _check(root)
        raise
    _check(root)
    return outcome.value


def entry_flags(name, mode=None):
    """Флаги записи как в кадре: скрытая (имя с точки), только чтение (нет ни одного права записи в `mode`)."""
    flags = tree_model.FLAG_HIDDEN if name.startswith('.') else 0
    if mode is not None and not mode & 0o222:
        flags |= tree_model.FLAG_READONLY
    return flags


def _micros(moment):
    return 0 if moment is None else int(moment.timestamp() * 1_000_000)


def _parts(relative):
    return tuple(part for part in relative.replace('\\', '/').split('/') if part and part != '.')


def _relative(root, path):
    """Путь события → кортеж имён от корня; путь вне корня — `None`."""
    base = root.watcher.path if root.watcher is not None else root.path
    fold = fold_case()
    for prefix in {base, root.path}:
        trimmed = prefix.rstrip('/\\')
        head = path[:len(trimmed)]
        if not ((head.casefold() == trimmed.casefold()) if fold else head == trimmed):
            continue
        rest = path[len(trimmed):]
        if rest in ('', '/', '\\'):
            return ()
        if rest[0] in ('/', os.sep):
            return _parts(rest[1:])
    return None


def _join(root, parts):
    """Путь записи в одном виде — с `/`, как корень рабочей папки и как пути тулов (`split_path` / `join_path`);
    раньше части рабочей папки клеились `os.sep`, и на Windows выходил смешанный `C:/…\\…` (письмо сессии gui 02.11).
    Родной вид для человека (`\\` на Windows) — забота показывающего."""
    base = root.path.replace('\\', '/') if root.key == WORKDIR_KEY else root.path
    if not parts:
        return base
    return base.rstrip('/\\') + '/' + '/'.join(parts)


def _root_of_node(node_id):
    for root in state.TREE_ROOTS.values_snapshot():
        if root.node == node_id:
            return root
    return None


def entry_path(entry_id):
    """Публичная функция `get_tree_entry_path` (письмо сессии gui 30.10): номер записи дерева из кадров → `{path,
    kind}` — путь в том виде, который принимают тулы модуля (рабочая папка — путь ОС, том — путь тома), вид как в
    записи кадра; записи нет (удалена, устарела, дерево не живёт) — `None`. Только память модели под её замком — без
    актов и без ФС, поэтому зовётся и из-под замка ядра. Прав не обходит: дальше читают и пишут тулы."""
    if not running() or isinstance(entry_id, bool) or not isinstance(entry_id, int):
        return None
    found = state.TREE.lineage(entry_id)
    if found is None:
        return None
    root_id, parts, kind = found
    root = _root_of_node(root_id)
    if root is None:
        return None
    return {'path': _join(root, parts), 'kind': kind}


def entry_id_of(path):
    """Путь, как его разложили тулы (`located.path`) → номер записи дерева или `None` (вне корней, нет в модели)."""
    if not running():
        return None
    wanted = path.replace('\\', '/').rstrip('/')
    fold = fold_case()
    for root in state.TREE_ROOTS.values_snapshot():
        base = root.path.replace('\\', '/').rstrip('/')
        head = wanted[:len(base)]
        if (head.casefold() == base.casefold()) if fold else head == base:
            if len(wanted) == len(base):
                return root.node
            if wanted[len(base)] != '/':
                continue
            return state.TREE.resolve(root.node, _parts(wanted[len(base) + 1:]))
    return None


def wanted_roots():
    """Корни, которые должны быть: `{ключ: (вид, имя в кадре, путь, объём)}`."""
    from modules.files.public import api
    path = api.working_dir()
    roots = {WORKDIR_KEY: (tree_model.WORKDIR, path, path, 0)}
    for volume in state.VDISKS.values_snapshot():
        if volume.sort == vdisks.GLOBAL and volume.visible:
            roots[volume.mount] = (tree_model.VOLUME, volume.name, vdisks.root_text(volume), volume.size)
    return roots


def create_model():
    settings = state.SETTINGS.snapshot_tree
    return tree_model.TreeModel(settings.budget_bytes, settings.max_entries, settings.journal_limit,
                                settings.context_idle_sec, fold_case=fold_case())


def fold_case():
    """Имена файлов на этой машине без различения регистра (Windows; macOS — по умолчанию; письмо gui 06.11)."""
    return state.PLATFORM in FOLD_CASE_PLATFORMS


def _announce(cut):
    """Один раз при превышении бюджета и один раз, когда дерево снова влезло (не на каждый кадр)."""
    if cut is None:
        return
    code = 'files.tree_cut' if cut else 'files.tree_whole'
    state.CTX.kernel_notify_atomic('INFO', code, {'budget_bytes': state.SETTINGS.snapshot_tree.budget_bytes})


def i_state(capture):
    """Дерево для I-кадра контекста захвата (под замком ядра: только память модели)."""
    if state.TREE is None:
        return None
    now = state.CTX.kernel_get_coarse_time_atomic().monotonic
    body, cut = state.TREE.i_state(capture.context_id, now)
    _announce(cut)
    return body


def p_state(capture, prev_i, prev_p_list):
    if state.TREE is None:
        return None
    now = state.CTX.kernel_get_coarse_time_atomic().monotonic
    body, cut = state.TREE.p_state(capture.context_id, tree_model.sent_seq(prev_i, prev_p_list), now)
    _announce(cut)
    return body


def restore():
    """Загрузка снимка (под замком ядра): записанное дерево не восстанавливается — реальная ФС главнее; учёт контекстов
    забыт, ФС пересканирует `rescan_all` по «загрузка кончилась»."""
    if state.TREE is not None:
        state.TREE.forget_views()


def running():
    return state.TREE is not None and state.TREE_RUNNING.get() != 0


def roots_changed():
    """Состав корней мог измениться (рабочая папка, глобальный том) — сверка задачей; из любого места кода модуля."""
    if running():
        state.CTX.kernel_spawn_task_non_atomic(reconcile, name='files.tree.reconcile')


async def start(payload=None):
    """Все модули загружены: дерево начинает жить."""
    if state.TREE is None or state.TREE_RUNNING.compare_exchange(0, 1) != 0:
        return None
    await reconcile()
    return None


async def rescan_all(payload=None):
    """Загрузка снимка кончилась: записанное дерево устарело — сверить корни и пересканировать ФС."""
    if not running():
        return None
    await reconcile()
    async with state.TREE_JOBS.held(state.alive):
        try:
            for root in tuple(state.TREE_ROOTS.values_snapshot()):
                await _scan(root, root.node, ())
        except _Stopped:
            return None                      # выгрузка во время обхода: модели больше нет
    return None


async def reconcile():
    async with state.TREE_JOBS.held(state.alive):
        try:
            await _reconcile()
        except _Stopped:
            return                           # выгрузка во время обхода нового корня


async def _reconcile():
    if not running():
        return
    wanted = wanted_roots()
    for key, root in state.TREE_ROOTS.snapshot():
        spec = wanted.get(key)
        if spec is None or spec[2] != root.path:
            _close(root)
            state.TREE_ROOTS.try_remove(key)
            state.TREE.remove_root(root.node)
    for key, (kind, name, path, size) in wanted.items():
        if state.TREE_ROOTS.contains(key):
            continue
        tree = state.TREE
        root = Root(key, tree, tree.add_root(kind, name, size), path)
        state.TREE_ROOTS.set(key, root)
        watcher = state.CTX.kernel_create_fs_watcher_atomic(path, True)
        watcher.on_change += _Handler(key)
        root.watcher = watcher
        await _until_watching(watcher)
        await _scan(root, root.node, ())                # первым же актом проверит, что модель ещё жива


async def _until_watching(watcher):
    """Наблюдение ставит первый такт наблюдателя: обход раньше него потерял бы изменения между концом обхода и началом
    наблюдения. Ждём выхода из режима `starting` квантами, не дольше `WATCH_START_QUANTA` (наблюдатель не поднялся —
    обход всё равно идёт: дерево без наблюдения лучше, чем без дерева)."""
    pause = AsyncManualResetEvent('files.tree.watch_start')
    for _quantum in range(WATCH_START_QUANTA):
        if watcher.mode != MODE_STARTING or not running():
            return
        await pause.try_wait_for(WATCH_START_QUANTUM)


def _close(root):
    if root.watcher is not None and not root.watcher.closed:
        root.watcher.close()


def stop():
    """Выгрузка модуля: наблюдатели закрыты, новых работ нет."""
    if state.TREE_RUNNING is not None:
        state.TREE_RUNNING.set(0)
    if state.TREE_ROOTS is not None:
        for root in state.TREE_ROOTS.values_snapshot():
            _close(root)


async def _scan(root, folder_id, parts):
    """Обход папки `parts` корня папка за папкой и сверка состава каждой с моделью. У каждой папки сначала —
    описание (`.folder.toml`): запечатанную не листаем вовсе, её содержимое не тратит ни обход, ни бюджет дерева;
    описание и файл значка в дерево не попадают. Выгрузка посреди обхода — `_Stopped` из акта (`_run`): частичный
    состав модель не затирает."""
    pending = [(parts, folder_id)]
    while pending:
        relative, node_id = pending.pop()
        path = _join(root, relative)
        mark = await _descriptor(root, path)
        state.TREE.mark(node_id, mark.sealed, mark.look, mark.icon)
        if mark.sealed:
            state.TREE.sync_children(node_id, {})
            continue
        entries = await _list(root, path)
        if entries is None:
            state.TREE.sync_children(node_id, {})
            continue
        hidden = {DESCRIPTOR} | ({mark.icon} if mark.icon else set())
        listing = {}
        for entry in entries:
            kind = entry_kind(entry)
            if kind is None or entry.name in hidden:
                continue
            listing[entry.name] = (kind, 0 if kind == tree_model.DIR else entry.size or 0, 0, _micros(entry.modified),
                                   entry_flags(entry.name))
        folders = state.TREE.sync_children(node_id, listing)
        pending.extend((relative + (name,), child) for name, child in folders.items())


async def _list(root, path):
    """Перечень папки (`DirEntry` с временем изменения) либо `None` — папки нет или она недоступна."""
    try:
        return await _run(root, DIR_LIST, path, True)
    except OSError:
        return None


class FolderMark:
    """Описание папки: запечатана ли, исключена ли из поиска и какой у неё значок."""
    __slots__ = ('sealed', 'look', 'icon', 'exclude_from_file_search')

    def __init__(self, sealed=False, look=None, icon=None, *, exclude_from_file_search=False):
        self.sealed, self.look, self.icon = sealed, look, icon
        self.exclude_from_file_search = exclude_from_file_search


async def _descriptor(root, path, *, with_icon=True):
    """Описание папки `.folder.toml` (письмо сессии gui 30.10): `[folder]`, `icon` — файл значка в этой же папке
    (SVG или PNG, не больше `ICON_MAX` байт), `sealed` — в дереве как файл, внутрь не заходить. Нет описания —
    обычная папка; описание битое или значок негодный — WARNING с причиной (раз на папку и причину), то, что годно,
    берётся (битый значок — без значка; битый файл описания — обычная папка)."""
    descriptor = child_path(path, DESCRIPTOR)
    found = await _info(root, descriptor)
    if found is None or not found.is_file:
        return FolderMark()
    if found.size > DESCRIPTOR_MAX:
        _warn(path, f'{DESCRIPTOR} is larger than {DESCRIPTOR_MAX} bytes')
        return FolderMark()
    try:
        data = await _run(root, BINARY_READ, descriptor, 0, DESCRIPTOR_MAX + 1)
        if len(data) > DESCRIPTOR_MAX:
            _warn(path, f'{DESCRIPTOR} is larger than {DESCRIPTOR_MAX} bytes')
            return FolderMark()
        folder = tomllib.loads(data.decode('utf-8')).get('folder', {})
    except OSError:
        return FolderMark()
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        _warn(path, f'{DESCRIPTOR} is not valid TOML: {error}')
        return FolderMark()
    if not isinstance(folder, dict):
        _warn(path, f'{DESCRIPTOR}: [folder] is not a table')
        return FolderMark()
    sealed = folder.get('sealed', False)
    if not isinstance(sealed, bool):
        _warn(path, f'{DESCRIPTOR}: sealed must be true or false')
        sealed = False
    excluded = folder.get('exclude_from_file_search', False)
    if not isinstance(excluded, bool):
        _warn(path, f'{DESCRIPTOR}: exclude_from_file_search must be true or false')
        excluded = False
    mark = FolderMark(sealed, exclude_from_file_search=excluded)
    icon = folder.get('icon')
    if icon is None:
        return mark
    if not isinstance(icon, str) or not icon or '/' in icon or '\\' in icon or icon in ('.', '..'):
        _warn(path, f'{DESCRIPTOR}: icon must be a file name in the same folder')
        return mark
    mark.icon = icon
    if with_icon:
        mark.look = await _icon(root, path, icon)
    return mark


async def folder_mark(path):
    """Описание для файловых тулов: та же проверка TOML, без чтения значка."""
    return await _descriptor(None, path, with_icon=False)


async def _icon(root, path, name):
    found = await _info(root, child_path(path, name))
    if found is None or not found.is_file:
        _warn(path, f'icon {name!r} is not a file in the folder')
        return None
    if found.size > ICON_MAX:
        _warn(path, f'icon {name!r} is larger than {ICON_MAX} bytes')
        return None
    try:
        data = bytes(await _run(root, FILE_READ, child_path(path, name)))
    except OSError:
        return None
    if data.startswith(PNG_SIGNATURE):
        return data, 'image/png'
    head = data[:1024].lstrip().lower()
    if head.startswith((b'<svg', b'<?xml')) and b'<svg' in data[:4096].lower():
        return data, 'image/svg+xml'
    _warn(path, f'icon {name!r} is neither SVG nor PNG')
    return None


def child_path(path, name):
    return path.rstrip('/\\') + ('/' if '/' in path or not path else os.sep) + name


def _warn(path, reason):
    if state.TREE_WARNED.try_add((path, reason), True):
        state.CTX.kernel_notify_atomic('WARNING', 'files.folder_descriptor_invalid', {
            'text': f'описание папки {path}: {reason} — папка в дереве обычная', 'path': path, 'reason': reason})


def entry_kind(entry):
    """Вид записи обхода или перечня папки (`TreeEntry`, `DirEntry`): папка, файл, иное (ссылка, устройство);
    исчезнувшая или недоступная — `None`."""
    if entry.is_dir:
        return tree_model.DIR
    if entry.is_file:
        return tree_model.FILE
    if entry.size is None:
        return None                          # исчез или недоступен на обходе — узнать нечего
    return tree_model.LINK


async def _info(root, path):
    try:
        return await _run(root, FILE_INFO, path)
    except OSError:
        return None


async def on_change(key, change):
    async with state.TREE_JOBS.held(state.alive):
        found, root = state.TREE_ROOTS.try_get(key)
        if not found or not _current(root):
            return
        try:
            await _apply(root, change)
        except _Stopped:
            return                           # модуль выгружен, пока работа ждала акта: модели больше нет


async def _apply(root, change):
    """Событие наблюдателя → модель (под очередью работ)."""
    parts = _relative(root, change.path)
    old = None
    if change.kind == RENAMED and change.old_path is not None:
        old = _relative(root, change.old_path)
    if parts is None:
        if old:
            await _look(root, old)                  # переименовали наружу: здесь его больше нет
        return
    if change.kind == RESCAN:
        await _rescan_near(root, parts)
        return
    if parts and _is_mark_file(root, parts):
        await _rescan_folder(root, parts[:-1])     # описание или значок папки — переоценить саму папку
        return
    if parts and state.TREE.inside_sealed(root.node, parts):
        return                                       # внутри запечатанной папки дереву смотреть нечего
    if old is not None:
        moved = old and parts and state.TREE.resolve(root.node, old)
        target = None if not parts else state.TREE.resolve(root.node, parts[:-1])
        if moved and target is not None and state.TREE.move(moved, target, parts[-1]):
            await _look(root, parts)
            return
        if old:
            await _look(root, old)
    await _look(root, parts)


async def _look(root, parts):
    """Поставить в модель то, что на диске по пути сейчас."""
    if not parts:
        await _scan(root, root.node, ())                # сам корень: состав целиком
        return
    parent = state.TREE.resolve(root.node, parts[:-1])
    info = await _info(root, _join(root, parts))
    if parent is None:
        if info is not None:
            await _rescan_near(root, parts[:-1])
        return
    if info is None:
        state.TREE.remove(parent, parts[-1])
        return
    kind = tree_model.DIR if info.is_dir else tree_model.FILE if info.is_file else tree_model.LINK
    if fold_case():                                     # имя записи — с диска, а не из пути события
        parts = parts[:-1] + (await _disk_name(root, parts),)
    known = state.TREE.child(parent, parts[-1])
    was_dir = known is not None and state.TREE.kind_of(known) == tree_model.DIR
    node_id = state.TREE.put(parent, parts[-1], kind, 0 if info.is_dir else info.size, _micros(info.created),
                             _micros(info.modified), entry_flags(parts[-1], info.mode))
    if node_id is not None and kind == tree_model.DIR and not was_dir:
        await _scan(root, node_id, parts)               # папку могли перенести внутрь целиком — её содержимое


async def _disk_name(root, parts):
    """Настоящее имя последнего компонента пути по листингу его папки: файловая система без различения регистра
    принимает путь в любом регистре, а в дереве должно стоять имя, как оно на диске. Не нашлось — имя из пути."""
    wanted = parts[-1].casefold()
    for entry in await _list(root, _join(root, parts[:-1])) or ():
        if entry.name.casefold() == wanted:
            return entry.name
    return parts[-1]


def _is_mark_file(root, parts):
    """Путь — описание папки или её файл значка (их в дереве нет, они меняют саму папку)."""
    if parts[-1] == DESCRIPTOR:
        return True
    folder = state.TREE.resolve(root.node, parts[:-1])
    return folder is not None and state.TREE.icon_of(folder) == parts[-1]


async def _rescan_folder(root, parts):
    folder = state.TREE.resolve(root.node, parts)
    if folder is None or state.TREE.kind_of(folder) not in tree_model.CONTAINERS:
        await _rescan_near(root, parts)
        return
    await _scan(root, folder, parts)


async def _rescan_near(root, parts):
    """Обход ближайшей известной модели папки над путём."""
    while parts:
        node_id = state.TREE.resolve(root.node, parts)
        if node_id is not None and state.TREE.kind_of(node_id) in tree_model.CONTAINERS:
            await _scan(root, node_id, parts)
            return
        parts = parts[:-1]
    await _scan(root, root.node, ())
