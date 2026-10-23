# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль работы с файлами — `files` (арх `architecture_module_files.md`), заход 1.

Затеняет всё семейство файловых актов ядра (`fs.*`, `fs.binary.*`, синхронные и `_async`) обёрнутыми актами:
обёртка-маршрутизатор (`router.py`) ведёт лентовые точки `/mnt/feed`, `/mnt/temp`, `/mnt/results` над лентами
(`feed.py`), каталоги-алиасы чужих модулей — их резолверами, реальные пути — телу (`acts/shadow.py`), а оно —
оригиналу ядра целиком. Любой тул любого модуля, скрипт TyphonHeavy или Python, команда оболочки получают вложения
лент как файлы бесплатно. Плюс рабочая папка `{{global.working_dir}}`, известные папки ОС, канонизация путей.

`init`: состояние → настройки → платформа → свои акты → затенения → публичные функции → рабочая папка. Подписок
нет. Виртуальные диски, тулы, утверждения, эффекторы, файловые события — следующими заходами."""
from kernel.acts.model import KIND_BARE, PUBLIC, SYNC
from kernel.modules.model import FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
from modules.files import router, schema, state

PLATFORMS = {'Windows': 'win32', 'Darwin': 'darwin'}


def _platform(ctx):
    system = ctx.kernel_get_act_atomic('sys.platform').run().value.system
    return PLATFORMS.get(system, 'linux')


def _acts(ctx):
    from modules.files.acts import known_dir, links
    from kernel.acts import ActArgument
    names = []
    for name, body, categories, description in known_dir.ACTS + links.ACTS:
        argument = ActArgument('kind', kind='str') if name == known_dir.NAME else ActArgument('path', kind='path')
        ctx.kernel_register_act_atomic(name, body, categories, (argument,), SYNC, description, kind=KIND_BARE,
                                       visibility=PUBLIC)
        names.append(name)
    state.ACTS = tuple(names)


def _shadows(ctx):
    from modules.files.acts import shadow
    names = []
    for name in router.shadowed_names():
        asynchronous = name != router.base_name(name) or router.base_name(name) in router.ASYNC_ONLY
        ctx.kernel_shadow_act_atomic(name, shadow.real_async if asynchronous else shadow.real,
                                     wrapper=router.make_wrapper(name))
        names.append(name)
    state.SHADOWED = tuple(names)


def _public_functions(ctx):
    from modules.files.public import api
    functions = (
        ('canonize_path', api.canonize_path, 'Канонизировать путь от базы: ссылки по одному компоненту, выход за '
         'базу и неоднозначности Windows — отказ; прав не проверяет.', FUNCTION_NON_ATOMIC),
        ('get_known_dir', api.get_known_dir, 'Путь известной папки ОС по виду (documents, user_home, temp, videos, '
         'pictures, music, downloads, desktop); нет у ОС — папка в «Документах».', FUNCTION_NON_ATOMIC),
        ('set_working_directory_pf', api.set_working_directory_pf, 'Сменить рабочую папку {{global.working_dir}} '
         '(путь канонизуется и обязан быть папкой) → прежнее значение.', FUNCTION_NON_ATOMIC),
        ('register_virtual_alias', api.register_virtual_alias, 'Зарегистрировать каталог-алиас: префикс пути и '
         'чистый резолвер «виртуальный путь → реальный».', FUNCTION_ATOMIC),
        ('unregister_virtual_alias', api.unregister_virtual_alias, 'Снять каталог-алиас по префиксу → был ли он.',
         FUNCTION_ATOMIC),
    )
    for name, function, description, function_class in functions:
        ctx.kernel_register_public_function_atomic(name, function, description, function_class)
    state.PUBLIC_FUNCTIONS = tuple(name for name, *_ in functions)


def _working_dir(ctx):
    from modules.files.public import api
    found, value = ctx.kernel_global_try_get_atomic(api.WORKING_DIR_VARIABLE)
    if not found or not value:
        ctx.kernel_global_set_atomic(api.WORKING_DIR_VARIABLE, api.default_working_dir())


def init(ctx):
    state.reset()
    state.CTX = ctx
    state.SETTINGS = ctx.kernel_get_module_settings_atomic(schema.FilesSettings)
    state.POINTS = tuple(state.SETTINGS.feed_projection.points)
    state.PLATFORM = _platform(ctx)
    _acts(ctx)
    _shadows(ctx)
    _public_functions(ctx)
    _working_dir(ctx)
    return None


def unload(ctx):
    """Обратный порядок: публичные функции → затенения (акты ядра возвращаются) → свои акты."""
    for name in reversed(state.PUBLIC_FUNCTIONS):
        ctx.kernel_unregister_public_function_atomic(name)
    for name in reversed(state.SHADOWED):
        ctx.kernel_unshadow_act_atomic(name)
    for name in reversed(state.ACTS):
        ctx.kernel_delete_act_atomic(name)
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None         # заход 1: кухни вне мира нет — лентовые точки живут в лентах, алиасы регистрируются заново


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None         # тулов в заходе 1 нет


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    raise RuntimeError(f'files has no tools in this build: {tool_activity.tool_name!r}')
