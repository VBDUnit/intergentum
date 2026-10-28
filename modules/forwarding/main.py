# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль пересылки последнего сообщения — `forwarding` (арх `architecture_module_forwarding.md`; ТЗ 2.4 часть II).

Рефлекс доставки: смерть любой активности пересылает её последнее сообщение эмиттеру (в слот) или, по мёртвой
цепочке, ближайшему живому предку. `init`: состояние → настройки → банк заглушки (файл синхронным актом, варианты
рендерером — вне замка) → одна синхронная подписка последней. Состояния в кадре снимка нет: функции состояния —
`None`; тулов нет — пер-туловая тройка не зовётся.
"""
import os

from modules.forwarding import schema, state, stub

FOLDER = os.path.dirname(__file__)                   # путь пакета абсолютный: папку модуля ядро импортирует по абсолютному пути
#: Производное событие «перед» операции `kernel_delete_activity_atomic` (пара `DELETE` менеджера активностей; наружу
#: пакет отдаёт только «после» — `ACTIVITY_DELETED_EVENT`): все пути смерти идут через одну дверь `_delete_one`.
BEFORE_ACTIVITY_DELETED = 'before_kernel_delete_activity_atomic'


def _settings(ctx):
    state.SETTINGS = ctx.kernel_get_module_settings_atomic(schema.ForwardingSettings)


def _stub_bank(ctx):
    state.STUBS = stub.load(ctx, FOLDER, state.SETTINGS.empty_feed_stub)


def _subscriptions(ctx):
    from kernel.events import FORM_SYNC
    from modules.forwarding.handlers import on_activity_deleting
    # Рефлекс рождает пары событий замены слота, декремента `compress.disable` на слоте и добавления сообщения; обратно
    # к удалению — только через смерть другой активности (асинхронно, затухает: каждая умирает один раз) — см.
    # докстринг обработчика.
    emits = ('before_kernel_replace_or_add_message_atomic', 'after_kernel_replace_or_add_message_atomic',
             'before_kernel_change_message_meta_atomic', 'after_kernel_change_message_meta_atomic',
             'before_kernel_add_message_atomic', 'after_kernel_add_message_atomic')
    state.SUBSCRIPTION = ctx.kernel_subscribe_atomic(BEFORE_ACTIVITY_DELETED, on_activity_deleting.on_activity_deleting,
                                                     FORM_SYNC, 0, emits=emits)


def init(ctx):
    state.reset()
    state.CTX = ctx
    _settings(ctx)
    _stub_bank(ctx)
    _subscriptions(ctx)
    return None


def unload(ctx):
    if state.SUBSCRIPTION is not None:
        ctx.kernel_unsubscribe_atomic(state.SUBSCRIPTION)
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
    return None
