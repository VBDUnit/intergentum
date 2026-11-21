# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настройки модуля на ходу (навык `modules` §7; `TZ_kernel_settings_live` К3): ядро следит за `settings.toml` и
выпускает «настройки модуля изменились». Новые значения проходят ту же проверку диапазонов, что при старте; не прошли —
WARNING и всё по-старому. Прошли — модуль их принимает и применяет:
- умолчания аргументов `launch_gui` — `kernel_update_tool_atomic` (следующий запуск интерфейса возьмёт новые);
- то, что помечено `apply = "hot"` (вид нод, меню, рубильник оператора, новый агент, хвост ленты, сроки загрузок), живые серверы читают
  из `state.SETTINGS` в момент действия; размер нод и настройки холста — ещё и уведомлением `look` всем окнам;
- адрес, трансляция, пределы живого сервера — его конфиг на время жизни: новые значения возьмёт следующий запуск."""
from kernel.modules import FUNCTION_ATOMIC, STATE_LOADED
from kernel.notifications import SEVERITY_WARNING
from kernel.tools import ToolChanges

from modules.gui import schema, state

MODULE = 'gui'
SUBSCRIBE = 'subscribe_settings_catalog_changed_event_atomic'
UNSUBSCRIBE = 'unsubscribe_settings_catalog_changed_event_atomic'


def announce(target):
    for server in state.SERVERS.values_snapshot():
        server.broadcaster.queue_notice('settings_changed', {'target': target})


def _events(ctx, module):
    if not ctx.kernel_module_exists_atomic(module):
        return set()
    return {item.name for item in ctx.kernel_get_module_public_functions_atomic(module)
            if item.function_class == FUNCTION_ATOMIC}


async def subscribe_catalogs(payload):
    ctx = state.CTX
    subscribed = []
    for info in ctx.kernel_get_modules_atomic(STATE_LOADED):
        if {SUBSCRIBE, UNSUBSCRIBE} <= _events(ctx, info.name):
            ctx.kernel_call_module_function_atomic(info.name, 'subscribe_settings_catalog_changed_event_atomic',
                                                   announce)
            subscribed.append(info.name)
    state.SETTINGS_CATALOG_SUBSCRIPTIONS = tuple(subscribed)


def unsubscribe_catalogs(ctx):
    for module in reversed(state.SETTINGS_CATALOG_SUBSCRIPTIONS):
        if UNSUBSCRIBE in _events(ctx, module):
            ctx.kernel_call_module_function_atomic(module, 'unsubscribe_settings_catalog_changed_event_atomic',
                                                   announce)


def message_editor_rich(ctx):
    name = 'inference_message_editor_rich'
    if ctx.kernel_module_exists_atomic('inference') and any(
            f.name == name and f.function_class == FUNCTION_ATOMIC
            for f in ctx.kernel_get_module_public_functions_atomic('inference')):
        return ctx.kernel_call_module_function_atomic('inference', name) is not False
    return True


async def on_settings_changed(payload):
    announce(payload.module)
    if payload.module == 'inference' and 'use_wysiwyg' in payload.changed:
        rich = message_editor_rich(state.CTX)
        for server in state.SERVERS.values_snapshot():
            server.broadcaster.queue_notice('message_editor_rich', rich)
    if payload.module != MODULE:
        return
    ctx = state.CTX
    try:
        settings = schema.check(payload.validated(schema.GuiSettings))
    except ValueError as error:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'gui.settings_rejected', {'reason': str(error)})
        return
    ctx.kernel_accept_module_settings_atomic(payload.values)
    state.SETTINGS = settings
    from modules.gui.tools import launch_gui
    ctx.kernel_update_tool_atomic(launch_gui.NAME,
                                  ToolChanges(arguments=launch_gui.descriptor(settings)['arguments']))
    from modules.gui.server.server import look_of
    look = look_of(settings)
    for server in state.SERVERS.values_snapshot():
        server.broadcaster.queue_notice('look', look)
        server.reach.rights_changed()                     # `[actions]` на ходу — тул отправки мог смениться
    from modules.gui.server import custom_tabs, tool_views
    tool_views.announce()                                 # `[views].trusted` на ходу — окно переподнимет виды
    custom_tabs.announce()                                #   и вкладки модулей
