# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль контроля бюджетов — `budget_control` (арх `architecture_module_budget_control.md`; ТЗ
`TZ_phase3_hints_budget.md` §5–§6).

Этаж 2 — счёт затрат активностей и комнат (всегда); этаж 3 — давление там, где у комнаты объявлен бюджет.
`init`: состояние → настройки и валидация → банки напоминаний (вне замка) → публичные функции → тул → подписки на
публичные события инференса (обязательная процедура; инференса нет — отказ `init`) → подписки ядра (повод
напоминаний, рождение агента, «все модули загружены») → тики сбросов и слепков — задачами модуля."""
import os

from modules.budget_control import schema, state

FOLDER = os.path.dirname(__file__)
INFERENCE = 'inference'
INFERENCE_EVENTS = (('before_send', 'on_before_send'), ('after_receive_completed', 'on_completed'),
                    ('after_receive_interrupted', 'on_interrupted'))
INSERTED_EVENTS = ('after_kernel_insert_message_after_atomic',)
AGENT_CREATED = ('after_kernel_create_agent_activity_atomic',)
ALL_LOADED = 'all_modules_loaded_atomic'


class BudgetInitError(RuntimeError):
    """Без инференса модуль бессмыслен (арх §3): источника фактов нет."""


def _settings(ctx):
    from kernel.notifications import SEVERITY_WARNING
    state.SETTINGS = ctx.kernel_get_module_settings_atomic(schema.BudgetSettings)
    for name, item in state.SETTINGS.derived.items():
        if item.enabled and item.formula == 'portion' and (item.portion_size <= 0 or item.portion_price <= 0):
            ctx.kernel_notify_atomic(SEVERITY_WARNING, 'budget_control.config_invalid',
                                     f'derived {name!r} is portioned but has no portion_size/portion_price')
    if state.SETTINGS.metrics.hardware_integrals:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'budget_control.config_invalid',
                                 'hardware integrals are on but there is no source yet: they stay at zero')


def _banks(ctx):
    from modules.budget_control import pressure
    state.BANKS = pressure.load_banks(ctx, FOLDER)


def _public_functions(ctx):
    from kernel.modules.model import FUNCTION_ASYNC, FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
    from modules.budget_control.public import api, gui, long
    for name, function, description in api.FUNCTIONS:
        ctx.kernel_register_public_function_atomic(name, function, description, FUNCTION_ATOMIC)
    for name, function, description in gui.FUNCTIONS:
        ctx.kernel_register_public_function_atomic(name, function, description, FUNCTION_ASYNC)
    ctx.kernel_register_public_function_atomic('budget_reset', long.budget_reset,
                                               'ручной сброс статьи комнаты (вниз, с барьером)', FUNCTION_NON_ATOMIC)
    ctx.kernel_register_public_function_atomic('budget_snapshot', long.budget_snapshot,
                                               'CSV-слепок затрат поддерева комнаты или мира → путь', FUNCTION_ASYNC)


def _tools(ctx):
    from modules.budget_control.tools import status
    for descriptor, body in status.TOOLS:
        ctx.kernel_register_tool_atomic(body=body, **descriptor)


def _inference_subscriptions(ctx):
    from kernel.modules.model import FUNCTION_NON_ATOMIC
    from modules.budget_control.handlers import inference
    if not ctx.kernel_module_exists_atomic(INFERENCE):
        raise BudgetInitError('the inference module is not loaded: budget_control has no source of facts')
    functions = {item.name: item for item in ctx.kernel_get_module_public_functions_atomic(INFERENCE)}
    out = []
    for event, handler in INFERENCE_EVENTS:
        name = f'subscribe_{event}_event_sync'
        if name not in functions:
            raise BudgetInitError(f'inference has no {name}: the public event contract changed')
        caller = (ctx.kernel_call_module_function_atomic if functions[name].function_class != FUNCTION_NON_ATOMIC
                  else ctx.kernel_call_module_function_non_atomic)
        out.append((event, caller(INFERENCE, name, getattr(inference, handler))))
    state.INFERENCE_SUBSCRIPTIONS = tuple(out)


def _subscriptions(ctx):
    from kernel.activities.manager import MESSAGE_ADDED_EVENTS
    from kernel.events import FORM_SYNC
    from modules.budget_control import pressure
    from modules.budget_control.handlers import lifecycle
    subscriptions = [ctx.kernel_subscribe_atomic(event, pressure.on_message_added, FORM_SYNC, 0)
                     for event in MESSAGE_ADDED_EVENTS]
    subscriptions += [ctx.kernel_subscribe_atomic(event, pressure.on_message_inserted, FORM_SYNC, 0)
                      for event in INSERTED_EVENTS]
    subscriptions += [ctx.kernel_subscribe_atomic(event, pressure.on_agent_created, FORM_SYNC, 0)
                      for event in AGENT_CREATED]
    subscriptions.append(ctx.kernel_subscribe_atomic(ALL_LOADED, lifecycle.on_all_loaded, FORM_SYNC, 0))
    state.SUBSCRIPTIONS = tuple(subscriptions)


def init(ctx):
    state.reset()
    state.CTX = ctx
    _settings(ctx)
    _banks(ctx)
    _public_functions(ctx)
    _tools(ctx)
    _inference_subscriptions(ctx)
    _subscriptions(ctx)
    return None


def unload(ctx):
    from kernel.modules.model import FUNCTION_NON_ATOMIC
    from modules.budget_control.public import api, gui
    from modules.budget_control.tools import status
    state.RUNNING.set(0)
    for task in state.TASKS:
        task.cancel()
    for subscription in reversed(state.SUBSCRIPTIONS):
        ctx.kernel_unsubscribe_atomic(subscription)
    if ctx.kernel_module_exists_atomic(INFERENCE):
        functions = {item.name: item for item in ctx.kernel_get_module_public_functions_atomic(INFERENCE)}
        for event, subscription in reversed(state.INFERENCE_SUBSCRIPTIONS):
            name = f'unsubscribe_{event}_event_sync'
            if name in functions:
                caller = (ctx.kernel_call_module_function_atomic if functions[name].function_class != FUNCTION_NON_ATOMIC
                          else ctx.kernel_call_module_function_non_atomic)
                caller(INFERENCE, name, subscription)
    for descriptor, _body in reversed(status.TOOLS):
        ctx.kernel_delete_tool_atomic(descriptor['name'])
    for name in (tuple(name for name, _f, _d in reversed(gui.FUNCTIONS)) + ('budget_snapshot', 'budget_reset')
                 + tuple(name for name, _f, _d in reversed(api.FUNCTIONS))):
        ctx.kernel_unregister_public_function_atomic(name)
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    """Закладка тика сбросов и время слепка — три цифры (арх §4); счётчики едут кадрами в мете носителей."""
    return {'last_tick': state.LAST_TICK.get(), 'last_snapshot': state.LAST_SNAPSHOT.get(),
            'conditions': {f'{room}|{article}': value for (room, article), value in state.LAST_CONDITION.snapshot()}}


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None                                           # вердикт: закладка едет только в I


def restore_state(ctx, i_state, p_state_list, load_params):
    """Закладка из I. Гейт против повторного сброса: результаты условий восстанавливаются как «прошлая проверка», и
    сброс случится только на переходе ложь → истина после загрузки (сброс, уже случившийся в мире, виден по `reset_at`
    в мете — она свежее закладки)."""
    if not i_state:
        return None
    state.LAST_TICK.set(int(i_state.get('last_tick') or 0))
    state.LAST_SNAPSHOT.set(int(i_state.get('last_snapshot') or 0))
    for key, value in (i_state.get('conditions') or {}).items():
        room, _, article = key.partition('|')
        state.LAST_CONDITION.set((room, article), bool(value))
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    """Рестарт — мгновенное чтение, идемпотентно."""
    from modules.budget_control.tools import status
    arguments = {name: value for name, value in tool_activity.arguments}

    async def restart():
        return await status.get_budget_status(**arguments)
    return restart
