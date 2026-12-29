# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль навыков — `skills` (арх `architecture_module_skills.md`; ТЗ 2.7).

Навык — методичка «как решать класс задач»: папка с `SKILL.md` (стандарт Agent Skills) на полке `.skills` модуля.
Агент видит навыки в описании тула `load_skill` (анонсы — резолвером описаний, по праву роли с ограничением
`skill_name`), зовёт `load_skill(имя)` — методичка ответом, права навыка — через Grant-API ролей. Сам модуль —
библиотекарь при полке: держит каталог, печатает, выдаёт права. `init`: состояние → настройки → первичный скан полок
(синхронными актами, вне замка) → публичные функции → тулы → обработчик запроса `skills.teach` (дальняя ветка
межкомнатного) → подписка на «все модули загружены» → наблюдатели полок;
`unload` — обратно. Своего состояния в кадре снимка нет: каталог — кеш, права и методички едут лентами."""
from modules.skills import schema, state


class SkillsSettingsError(ValueError):
    """Значение настройки модуля навыков вне допустимых."""


def _settings(ctx):
    settings = ctx.kernel_get_module_settings_atomic(schema.SkillsSettings)
    if settings.announce.defective_mode not in schema.DEFECTIVE_MODES:
        raise SkillsSettingsError(f'[announce].defective_mode = {settings.announce.defective_mode!r}: допустимо '
                                  f'{", ".join(schema.DEFECTIVE_MODES)}')
    state.SETTINGS = settings


def _scan(ctx):
    from modules.skills.shelf import catalog
    state.CATALOG = catalog.scan(ctx)


def _public_functions(ctx):
    from modules.skills.public import api
    state.PUBLIC = tuple(name for name, *_ in api.FUNCTIONS)
    for name, function, function_class, description in api.FUNCTIONS:
        ctx.kernel_register_public_function_atomic(name, function, description, function_class)


def _tools(ctx):
    from modules.skills.tools import authoring, listing, load
    state.TOOLS = tuple(ctx.kernel_register_tool_non_atomic(body=body, **descriptor).name
                        for descriptor, body in load.TOOLS + listing.TOOLS + authoring.TOOLS)


def _request_handlers(ctx):
    from modules.skills.handlers import requests
    state.REQUEST_HANDLERS = (ctx.kernel_register_request_handler_atomic(requests.KIND, requests.on_teach_request),)


def _subscriptions(ctx):
    from kernel.events import FORM_SYNC
    from kernel.modules import ALL_MODULES_LOADED
    from modules.skills.handlers import watch
    state.SUBSCRIPTIONS = (ctx.kernel_subscribe_atomic(ALL_MODULES_LOADED, watch.on_all_modules_loaded, FORM_SYNC, 0),)


def _watchers(ctx):
    from modules.skills.handlers import watch
    state.WATCHERS = watch.watch(ctx, state.CATALOG.modules)


def init(ctx):
    state.reset()
    state.CTX = ctx
    _settings(ctx)
    _scan(ctx)
    _public_functions(ctx)
    _tools(ctx)
    _request_handlers(ctx)
    _subscriptions(ctx)
    _watchers(ctx)
    return None


def unload(ctx):
    from kernel.tools import ToolInUseError
    for watcher in state.WATCHERS:
        watcher.close()
    for subscription in state.SUBSCRIPTIONS:
        ctx.kernel_unsubscribe_atomic(subscription)
    for handler in state.REQUEST_HANDLERS:
        ctx.kernel_unregister_request_handler_atomic(handler)
    for name in state.TOOLS:
        try:
            ctx.kernel_delete_tool_atomic(name)
        except ToolInUseError:
            pass                                         # живая порождённая активность: остаток снимет ядро по журналу
    for name in state.PUBLIC:
        ctx.kernel_unregister_public_function_atomic(name)
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    from modules.skills.tools import restart
    return restart.body(tool_activity)
