# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль работы с файлами — `files` (арх `architecture_module_files.md`), заходы 1–2.

Затеняет всё семейство файловых актов ядра (`fs.*`, `fs.binary.*`, синхронные и `_async`) обёрнутыми актами:
обёртка-маршрутизатор (`router.py`) ведёт лентовые точки `/mnt/attachments_in_feed_as_files/<id>` над лентами
(`feed.py`), виртуальные диски — FAT32-телом, реальные пути — телу (`acts/shadow.py`), а оно —
оригиналу ядра целиком. Любой тул любого модуля, скрипт TyphonHeavy или Python, команда оболочки получают вложения
лент как файлы бесплатно. Плюс рабочая папка `{{global.working_dir}}`, известные папки ОС, канонизация путей.

Заход 2 — тулы агентов (арх §7), каждый с `virt_`-двойником: листинг и чтение.

`init`: состояние → настройки → платформа → свои акты (с актами томов) → затенения → утверждения → эффекторы →
публичные функции → рабочая папка → тулы → стартовые диски → подписки (жизнь приватных дисков). Заход 3 —
виртуальные диски (`vdisks.py`, `acts/vdisk*.py`). Файловые события — следующим заходом."""
import types

from kernel.acts.model import ASYNC, KIND_ATOMIC, KIND_BARE, KIND_WRAPPED, PRIVATE, PUBLIC, SYNC
from kernel.modules.model import FUNCTION_ASYNC, FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
from modules.files import router, schema, state

PLATFORMS = {'Windows': 'win32', 'Darwin': 'darwin'}


def _platform(ctx):
    system = ctx.kernel_get_act_atomic('sys.platform').run().value.system
    return PLATFORMS.get(system, 'linux')


def _acts(ctx):
    from modules.files.acts import known_dir, links, listing
    from kernel.acts import ActArgument
    from kernel.acts import names as act_names
    names = []
    for name, body, categories, description in known_dir.ACTS + links.ACTS:
        argument = ActArgument('kind', kind='str') if name == known_dir.NAME else ActArgument('path', kind='path')
        wrapper = router.read_link_wrapper if name == links.NAME else None
        ctx.kernel_register_act_atomic(name, body, categories, (argument,), SYNC, description,
                                       kind=KIND_WRAPPED if wrapper else KIND_BARE, visibility=PUBLIC, wrapper=wrapper)
        names.append(name)
    for name, body, mode, prototype in (
            (listing.NAME, listing.names, SYNC, act_names.FS_DIR_LIST_ACT_NAME),
            (listing.ASYNC_NAME, listing.names_async, ASYNC, act_names.async_twin(act_names.FS_DIR_LIST_ACT_NAME))):
        ctx.kernel_register_act_atomic(name, body, ('local', 'filesystem'), (ActArgument('path', kind='path'),),
                                       mode, 'имена и виды детей папки без получения размеров файлов',
                                       kind=KIND_WRAPPED, visibility=PUBLIC, wrapper=router.make_wrapper(prototype))
        names.append(name)
    names += _vdisk_acts(ctx)
    state.ACTS = tuple(names)


def _vdisk_acts(ctx):
    """Акты томов (арх §10): приватные — их зовут только тулы и публичные функции модуля (квоты, хозяин, теневая
    копия — в коде модуля); тела — в карантине (`acts/vdisk.py`)."""
    from kernel.acts import ActArgument
    from modules.files import vdisks
    from modules.files.acts import vdisk
    categories = ('local', 'filesystem')
    volume = ActArgument('name', kind='str', description='имя тома в либе')
    ctx.kernel_register_act_atomic(
        vdisks.ACT_CREATE, vdisk.volume_create, categories,
        (volume, ActArgument('size', kind='int'), ActArgument('cluster', kind='int'),
         ActArgument('encryption', kind='str'), ActArgument('label', kind='str')),
        SYNC, 'создать том: сегмент разделяемой памяти и FAT32', kind=KIND_BARE, visibility=PRIVATE)
    ctx.kernel_register_act_atomic(vdisks.ACT_DELETE, vdisk.volume_delete, categories, (volume,), SYNC,
                                   'снести том и освободить сегмент', kind=KIND_BARE, visibility=PRIVATE)
    ctx.kernel_register_act_atomic(vdisks.ACT_LIST, vdisk.volume_list, categories, (), SYNC,
                                   'перечень живых томов (видимые вызывающему)', kind=KIND_WRAPPED,
                                   visibility=PRIVATE, wrapper=vdisks.list_wrapper)
    key = ActArgument('key', secret=True, kind='str', description='ключ (пароль) дампа; пусто — открытый')
    ctx.kernel_register_act_atomic(
        vdisks.ACT_DUMP, vdisk.volume_dump, categories,
        (volume, ActArgument('format', kind='str'), ActArgument('compress', kind='bool'), key), ASYNC,
        'образ тома байтами: дамп либы или образ диска (img, img-mbr, vhd)', kind=KIND_BARE, visibility=PRIVATE)
    ctx.kernel_register_act_atomic(
        vdisks.ACT_LOAD, vdisk.volume_load, categories,
        (ActArgument('data', kind='bytes'), volume, ActArgument('encryption', kind='str'), key), ASYNC,
        'поднять том из байтов образа', kind=KIND_BARE, visibility=PRIVATE)
    # ВРЕМЕННОЕ РЕШЕНИЕ ДО РЕФОРМЫ ЯДРА ПО ОБЯЗАТЕЛЬНЫМ ФУНКЦИЯМ МОДУЛЯ: кадр тома для снимков — атомарным актом под
    # замком ядра (тома до `vdisks.SNAPSHOT_LIMIT`), см. `vdisk_snapshots`.
    ctx.kernel_register_act_atomic(
        vdisks.ACT_CAPTURE, vdisk.volume_capture, categories,
        (volume, ActArgument('known_generation', description='поколение, которое уже есть в цепочке; None — нет')),
        SYNC, 'кадр тома для снимка мира: поколение и, если изменился, сырой снимок с ключом', kind=KIND_ATOMIC,
        visibility=PRIVATE)
    ctx.kernel_register_act_atomic(
        vdisks.ACT_RESTORE, vdisk.volume_restore, categories,
        (ActArgument('image', kind='bytes'), volume, ActArgument('key', secret=True, kind='bytes')), ASYNC,
        'поднять том из сырого снимка (загрузка снимка мира)', kind=KIND_BARE, visibility=PRIVATE)
    from modules.files import vdisk_shared
    ctx.kernel_register_act_atomic(vdisk_shared.ACT_SHARE, vdisk.volume_share, categories, (volume,), SYNC,
                                   'ручка тома и ключ для подключения другого процесса', kind=KIND_BARE,
                                   visibility=PRIVATE)
    ctx.kernel_register_act_atomic(
        vdisk_shared.ACT_ATTACH, vdisk.volume_attach, categories,
        (volume, ActArgument('handle', kind='dict'), ActArgument('key', secret=True, kind='bytes')), SYNC,
        'подключиться к тому другого процесса', kind=KIND_BARE, visibility=PRIVATE)
    return [vdisks.ACT_CREATE, vdisks.ACT_DELETE, vdisks.ACT_LIST, vdisks.ACT_DUMP, vdisks.ACT_LOAD,
            vdisks.ACT_CAPTURE, vdisks.ACT_RESTORE, vdisk_shared.ACT_SHARE, vdisk_shared.ACT_ATTACH]


def _subscriptions(ctx):
    """Жизнь приватных дисков: учёт держателей — синхронно под замком ядра, снос томов — задачей после удаления."""
    from kernel.events import FORM_ASYNC_TASK, FORM_SYNC
    from kernel.modules import ALL_MODULES_LOADED
    from kernel.snapshots.model import SNAPSHOT_LOADED
    from modules.files import tree_scan, vdisk_shared, vdisk_snapshots, workspace_seed
    from modules.files.handlers import feed_streams
    from modules.files.handlers import vdisk_lifecycle as life
    pairs = [(name, life.on_activity_created, FORM_SYNC) for name in life.CREATED]
    pairs += [(life.DELETED, life.on_activity_deleted, FORM_SYNC),
              (life.ROOM_DELETING, life.on_room_deleting, FORM_SYNC),
              (life.ROOM_DELETED, life.on_room_deleted, FORM_SYNC),
              (life.DELETED, life.reap, FORM_ASYNC_TASK), (life.ROOM_DELETED, life.reap, FORM_ASYNC_TASK),
              (life.DELETED, feed_streams.on_activity_deleted, FORM_ASYNC_TASK),
              (SNAPSHOT_LOADED, vdisk_snapshots.apply_pending, FORM_ASYNC_TASK),
              (SNAPSHOT_LOADED, tree_scan.rescan_all, FORM_ASYNC_TASK),
              (vdisk_shared.BROADCAST_ARRIVED, vdisk_shared.on_wave, FORM_ASYNC_TASK),
              (ALL_MODULES_LOADED, workspace_seed.on_modules_loaded, FORM_ASYNC_TASK),
              (vdisk_shared.ALL_MODULES_LOADED, vdisk_shared.on_ready, FORM_ASYNC_TASK),
              (vdisk_shared.ALL_MODULES_LOADED, tree_scan.start, FORM_ASYNC_TASK)]
    state.SUBSCRIPTIONS = tuple(ctx.kernel_subscribe_atomic(name, handler, form, 0) for name, handler, form in pairs)
    state.REQUEST_HANDLERS = (ctx.kernel_register_request_handler_atomic(vdisk_shared.GLOBAL_KIND,
                                                                         vdisk_shared.on_global),)


def _tree(ctx):
    """Модель дерева файлов для кадров снимков (письмо gui 27.10) — память; наблюдатели и обходы — когда загрузились
    все модули (`tree_scan.start`)."""
    from modules.files import tree_scan
    state.TREE = tree_scan.create_model()


def _startup_disks(ctx):
    """Соль имён томов на эту загрузку (акт случайности). Стартовые диски `[vdisks].startup` (арх §13) — глобальные,
    их обеспечивает головной процесс, когда загрузились все модули (`vdisk_shared.on_ready`): есть — подключиться,
    нет — создать (решение владельца 23.10)."""
    state.VDISK_SALT = ctx.kernel_get_act_atomic('sys.random.bytes').run(8).value.hex()


def _shadows(ctx):
    from modules.files.acts import shadow
    names = []
    for name in router.shadowed_names():
        asynchronous = name != router.base_name(name) or router.base_name(name) in router.ASYNC_ONLY
        ctx.kernel_shadow_act_atomic(name, shadow.real_async if asynchronous else shadow.real,
                                     wrapper=router.make_wrapper(name))
        names.append(name)
    state.SHADOWED = tuple(names)


def _assertions(ctx):
    from modules.files.assertions import files
    for descriptor in files.ASSERTIONS:
        ctx.kernel_register_assertion_atomic(**descriptor)
    state.ASSERTIONS = tuple(descriptor['name'] for descriptor in files.ASSERTIONS)


def _effectors(ctx):
    from modules.files.effectors import converters
    names = []
    for effector in converters.effectors():
        ctx.kernel_register_effector_atomic(effector)
        names.append(effector.name)
    state.EFFECTORS = tuple(names)


def _public_functions(ctx):
    from modules.files import tree_scan
    from modules.files.public import api
    functions = (
        ('canonize_path', api.canonize_path, 'Канонизировать путь от базы: ссылки по одному компоненту, выход за '
         'базу и неоднозначности Windows — отказ; прав не проверяет.', FUNCTION_NON_ATOMIC),
        ('write_path_key', api.write_path_key, 'Компонентный ключ канонического пути для сравнения целей записи '
         'на принимающем носителе; прав не проверяет.', FUNCTION_NON_ATOMIC),
        ('is_virtual_path', api.is_virtual_path, 'Путь на виртуальном носителе (лентовые точки, тома в ОЗУ)? Та же '
         'логика, что утверждение path.on_virtual: относительный — от рабочей папки, путь канонизуется; → bool.',
         FUNCTION_NON_ATOMIC),
        ('allowed_working_directory', api.allowed_working_directory,
         'Подобрать декларацию рабочей папки по проверкам вызовов; read_only ограничивает подбор чтением.', FUNCTION_ASYNC),
        ('feed_directories', api.feed_directories, 'Доступные папки вложений: корень, своя лента и лента эмиттера.',
         FUNCTION_ATOMIC),
        ('feed_input_files', api.feed_input_files, 'Бинарные входы текущего вызова и их имена в файловой проекции.',
         FUNCTION_NON_ATOMIC),
        ('feed_attachment', api.feed_attachment, 'Существующий бинарный чанк по абсолютному пути к вложению.',
         FUNCTION_ATOMIC),
        ('get_known_dir', api.get_known_dir, 'Путь известной папки ОС по виду (documents, user_home, temp, videos, '
         'pictures, music, downloads, desktop); нет у ОС — папка в «Документах».', FUNCTION_NON_ATOMIC),
        ('set_working_directory_pf', api.set_working_directory_pf, 'Сменить рабочую папку {{global.working_dir}} '
         '(путь канонизуется и обязан быть папкой) → прежнее значение.', FUNCTION_NON_ATOMIC),
        ('get_tree_entry_path', tree_scan.entry_path, 'Номер записи дерева файлов из кадров → {path, kind} (путь, '
         'который принимают тулы модуля) или None; только память модели, без актов.', FUNCTION_ATOMIC),
    )
    from modules.files.public import binary, disks, gui
    functions += tuple((name, function, description, FUNCTION_ASYNC if asynchronous else FUNCTION_NON_ATOMIC)
                       for name, function, description, asynchronous in binary.FUNCTIONS + disks.FUNCTIONS)
    functions += tuple((name, function, description, FUNCTION_ASYNC) for name, function, description in gui.FUNCTIONS)
    for name, function, description, function_class in functions:
        ctx.kernel_register_public_function_atomic(name, function, description, function_class)
    state.PUBLIC_FUNCTIONS = tuple(name for name, *_ in functions)


def _tools(ctx):
    """Каждый тул и его `virt_`-двойник (тело двойника одно на всех — `common.virtual_twin`)."""
    from modules.files.tools import binary, common, disks, editing, listing, reading, search, writing
    names = []
    bodies = {}
    contracts = {}
    every = (listing.descriptors() + reading.descriptors() + writing.descriptors() + editing.descriptors()
             + search.descriptors() + binary.descriptors() + disks.descriptors())
    for descriptor, body, contract in every:
        ctx.kernel_register_tool_atomic(body=body, **descriptor)
        names.append(descriptor['name'])
        bodies[descriptor['name']] = body
        contracts[descriptor['name']] = contract
        twin = common.virtual_twin_descriptor(descriptor)
        ctx.kernel_register_tool_atomic(body=common.virtual_twin, **twin)
        names.append(twin['name'])
    state.TOOL_BODIES = types.MappingProxyType(bodies)
    state.TOOL_CONTRACTS = types.MappingProxyType(contracts)
    state.TOOLS = tuple(names)


def _working_dir(ctx):
    from modules.files.public import api
    found, value = ctx.kernel_global_try_get_atomic(api.WORKING_DIR_VARIABLE)
    if not found or not value:
        path, created = api.create_default_working_dir()
        if created and state.SETTINGS.working_dir.seed:
            state.WORKSPACE_SEED.set(path)
        ctx.kernel_global_set_atomic(api.WORKING_DIR_VARIABLE, path)


def init(ctx):
    state.reset()
    state.CTX = ctx
    state.SETTINGS = ctx.kernel_get_module_settings_atomic(schema.FilesSettings)
    state.PLATFORM = _platform(ctx)
    _acts(ctx)
    _shadows(ctx)
    _assertions(ctx)
    _effectors(ctx)
    _public_functions(ctx)
    _working_dir(ctx)
    _tools(ctx)
    _startup_disks(ctx)
    _tree(ctx)
    _subscriptions(ctx)
    return None


def unload(ctx):
    """Обратный порядок: тулы (живые исполнения ядро уже остановило) → публичные функции → затенения (акты ядра
    возвращаются) → свои акты."""
    from kernel.tools import ToolInUseError
    for subscription in state.SUBSCRIPTIONS:
        ctx.kernel_unsubscribe_atomic(subscription)
    for kind in state.REQUEST_HANDLERS:
        ctx.kernel_unregister_request_handler_atomic(kind)
    for name in reversed(state.TOOLS):
        try:
            ctx.kernel_delete_tool_atomic(name)
        except ToolInUseError:
            pass        # живое исполнение держит имя до своего конца — остаток снимет ядро по журналу
    for name in reversed(state.PUBLIC_FUNCTIONS):
        ctx.kernel_unregister_public_function_atomic(name)
    for name in reversed(state.EFFECTORS):
        ctx.kernel_delete_effector_atomic(name)
    for name in reversed(state.ASSERTIONS):
        ctx.kernel_delete_assertion_atomic(name)
    from modules.files import tree_scan, vdisks
    tree_scan.stop()                            # наблюдатели закрыты, снос томов ниже сверку корней не зовёт
    # CANON-QUESTION: арх §2 — «unload: финальные дампы по save_policy», но unload синхронный, а дамп — асинхронный
    # акт (арх §10): при выгрузке тома сносятся без сохранения.
    for volume in state.VDISK_DYING.values_snapshot() + state.VDISKS.values_snapshot():
        vdisks.delete(volume)                   # сегменты разделяемой памяти не переживают модуль
    for name in reversed(state.SHADOWED):
        ctx.kernel_unshadow_act_atomic(name)
    for name in reversed(state.ACTS):
        ctx.kernel_delete_act_atomic(name)
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    """Виртуальные диски и дерево файлов (ключ `tree`); лентовые точки живут в лентах."""
    from modules.files import tree_model, tree_scan, vdisk_snapshots
    return tree_model.combine(vdisk_snapshots.i_state(capture), tree_scan.i_state(capture))


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    from modules.files import tree_model, tree_scan, vdisk_snapshots
    return tree_model.combine(vdisk_snapshots.p_state(capture, prev_i, prev_p_list),
                              tree_scan.p_state(capture, prev_i, prev_p_list))


def restore_state(ctx, i_state, p_state_list, load_params):
    from modules.files import tree_scan, vdisk_snapshots
    vdisk_snapshots.restore(i_state, p_state_list)
    tree_scan.restore()
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None         # всё для повтора — в записи активности: аргументы вызова


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    from modules.files import snapshot
    return snapshot.restore_body(tool_activity)
