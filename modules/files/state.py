# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля работы с файлами — только то, чего в сущностях ядра нет: контекст, настройки, разобранные
лентовые точки, тома виртуальных дисков и имена своих регистраций для снятия в `unload`.

Лент и файлов модуль у себя не держит: список лентовой точки — каждый раз сканирование ленты заново (словарей нет —
иначе «файл в списке есть, а не открывается»). Скоупы «только виртуальные носители» и «своя конфигурация точек» —
переменные контекста исполнения (переживают `await`, в потоки переезжают обёртками слоя `sync/`)."""
import contextlib
import contextvars

from sync.async_floor import AsyncLock
from sync.atomic import Atomic
from sync.collections_rw import ReadWriteDict

CTX = None
SETTINGS = None
#: Каталог, созданный в init и ожидающий стартовых файлов от загруженных модулей.
WORKSPACE_SEED = None
#: Платформа машины (`win32` / `linux` / `darwin`) — один раз в `init` актом `sys.platform`: Windows-правила путей.
PLATFORM = None
#: Лентовые точки: кортеж `FeedPointSettings` из настроек (арх §13); скоуп `feed_projection` подменяет на вызов.
POINTS = ()
#: Виртуальные диски (арх §12 «теневая копия параметров томов»): точка монтирования (casefold) → `vdisks.Volume`.
#: Источник для маршрутной проверки видимости и снимков; живые тома — в карантине тел актов.
VDISKS = None
#: Держатели приватных томов: точка монтирования → `Atomic(frozenset id активностей)` (`vdisks.track`).
VDISK_HOLDERS = None
#: Обречённые тома (держателей не осталось): точка монтирования → `Volume`; снос актом — задачей.
VDISK_DYING = None
#: Дампы при удалении в окне лимита: хозяин диска (`None` — глобальные) → кортеж моментов грубых часов ядра.
VDISK_DUMPS = None
#: Итог цепочки состояний снимка (параметры томов, содержимое) до «загрузка кончилась» — `Atomic` (`vdisk_snapshots`).
VDISK_RESTORE = None
#: Наблюдения за путями на томах (затенённый `fs.watch.*`, ТЗ `TZ_kernel_fs_watcher` часть 2): метка-талон →
#: `vdisk_watch.Watch` (том, путь внутри, рекурсия, очередь записок о наших записях с автором).
VDISK_WATCHES = None
#: Соль имён томов в либе на эту загрузку модуля: два процесса системы (и два ядра в одном процессе тестов) не
#: сталкиваются именами сегментов. Подключение к чужому глобальному диску — по ручке, не по имени.
VDISK_SALT = ''
#: Дерево файлов в кадрах снимков (письмо gui 27.10): модель `tree_model.TreeModel`, корни (ключ → `tree_scan.Root`),
#: очередь работ (события, обходы, сверка корней — по одной), признак «дерево живёт» (с «все модули загружены» до
#: выгрузки).
TREE = None
TREE_ROOTS = None
TREE_JOBS = None
#: Предупреждения об описаниях папок, уже сказанные: `(путь, причина)` — раз на папку и причину.
TREE_WARNED = None
TREE_RUNNING = None
#: Открытые потоки записи лентовых точек (`feed_stream`): меченый талон → `feed_stream.Stream`; номер следующего.
FEED_STREAMS = None
FEED_STREAM_NUMBERS = None
#: Подписки модуля на события и обработчики запросов между мирами (снимает сам модуль в `unload`).
SUBSCRIPTIONS = ()
REQUEST_HANDLERS = ()
#: Имена затенённых актов ядра — для расстенения в `unload`.
SHADOWED = ()
#: Имена своих актов и публичных функций.
ACTS = ()
ASSERTIONS = ()
EFFECTORS = ()
PUBLIC_FUNCTIONS = ()
#: Тулы (заход 2): имена зарегистрированных (с `virt_`-двойниками), тела оригиналов по имени (двойник зовёт тело
#: оригинала), контракт восстановления по имени оригинала (`restart` / `abort`).
TOOLS = ()
TOOL_BODIES = {}
TOOL_CONTRACTS = {}
#: Замки файлов для записи «только если файл ещё такой» (`expect`, арх §7): набор фиксированный, замок — по хешу
#: канонического пути (память не растёт с числом путей; совпадение хешей двух путей — лишь общая очередь).
FILE_LOCK_COUNT = 64
FILE_LOCKS = ()

#: «Только виртуальные носители» (арх §8): `None` — запрета нет; `True` — любые виртуальные; имя диска — только он.
VIRTUAL_ONLY = contextvars.ContextVar('files_virtual_only', default=None)


@contextlib.contextmanager
def virtual_drives_only(disk=True):
    """Скоуп «только виртуальные носители» (арх §8, v26.53-y): единственная форма — `with`; выход гарантирован и при
    исключении, голой пары «войти / выйти» нет. `disk` — `True` (любые виртуальные) или имя диска."""
    token = VIRTUAL_ONLY.set(disk)
    try:
        yield
    finally:
        VIRTUAL_ONLY.reset(token)

#: Своя конфигурация лентовых точек на вызов (арх §13 `with feed_projection(config)`); `None` — из настроек.
PROJECTION = contextvars.ContextVar('files_feed_projection', default=None)


def reset():
    global CTX, SETTINGS, PLATFORM, POINTS, SHADOWED, ACTS, ASSERTIONS, EFFECTORS, PUBLIC_FUNCTIONS, TOOLS, \
        TOOL_BODIES, TOOL_CONTRACTS, FILE_LOCKS, VDISKS, VDISK_HOLDERS, VDISK_DYING, VDISK_DUMPS, VDISK_RESTORE, \
        VDISK_SALT, VDISK_WATCHES, SUBSCRIPTIONS, REQUEST_HANDLERS, TREE, TREE_ROOTS, TREE_JOBS, TREE_RUNNING, \
        TREE_WARNED, FEED_STREAMS, FEED_STREAM_NUMBERS, WORKSPACE_SEED
    CTX = None
    FEED_STREAMS = ReadWriteDict('files.feed_streams')
    FEED_STREAM_NUMBERS = Atomic(0)
    TREE = None
    TREE_ROOTS = ReadWriteDict('files.tree_roots')
    TREE_JOBS = AsyncLock('files.tree_jobs')
    TREE_WARNED = ReadWriteDict('files.tree_warned')
    TREE_RUNNING = Atomic(0)
    SETTINGS = None
    WORKSPACE_SEED = Atomic(None)
    PLATFORM = None
    POINTS = ()
    VDISKS = ReadWriteDict('files.vdisks')
    VDISK_HOLDERS = ReadWriteDict('files.vdisk_holders')
    VDISK_DYING = ReadWriteDict('files.vdisk_dying')
    VDISK_DUMPS = ReadWriteDict('files.vdisk_dumps')
    VDISK_RESTORE = Atomic(None)
    VDISK_WATCHES = ReadWriteDict('files.vdisk_watches')
    VDISK_SALT = ''
    SUBSCRIPTIONS = ()
    REQUEST_HANDLERS = ()
    SHADOWED = ()
    ACTS = ()
    ASSERTIONS = ()
    EFFECTORS = ()
    PUBLIC_FUNCTIONS = ()
    TOOLS = ()
    TOOL_BODIES = {}
    TOOL_CONTRACTS = {}
    FILE_LOCKS = tuple(AsyncLock(f'files.file_lock.{index}') for index in range(FILE_LOCK_COUNT))


def file_lock(path):
    """Замок записи файла по каноническому пути."""
    return FILE_LOCKS[hash(path) % FILE_LOCK_COUNT]


def file_locks(*paths):
    """Замки нескольких путей (перенос, копирование) — без повторов и в одном порядке на всех: встречные операции
    над той же парой не держат друг друга."""
    indexes = sorted({hash(path) % FILE_LOCK_COUNT for path in paths})
    return tuple(FILE_LOCKS[index] for index in indexes)


def alive():
    """Предикат актуальности ожиданий модуля (Правило 3): контекст модуля жив — ждать ещё осмысленно."""
    ctx = CTX
    return ctx is not None and ctx.is_alive
