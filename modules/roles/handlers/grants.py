# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Источник события `grants_changed` (арх ролей §8а, §13, §16): синхронные подписки на события ядра о сообщениях лент.
Обработчик смотрит мету сообщения до и после операции: есть правовая метка из `[grants_changed].markers` — права
изменились, и модуль ставит рассылку для этой активности. Сам обработчик ничего не пишет и никого не зовёт — только
проверка меты и постановка задачи (`public/events.py`).

Где видно «до»: у правки меты — список изменений ключей (`meta_changes`: было → стало), у правки содержимого мета не
меняется, у одиночного удаления сообщение едет в нагрузке живым. Пачечные замены (диапазон, по мете, по индексам) во
«после» отдают только id убранных сообщений — их метку модуль читает в «перед», пока они ещё в ленте. Вето другого
подписчика после «перед» даст лишнее событие — оно уведомление «переспроси», не утверждение, и лишнее безвредно;
потерянное — нет. Мета чанков права не меняет — её события не смотрятся. Вливание снимка — не изменение прав
по ходу работы (реакторы его пропускают, 090)."""
from kernel.activities import MessageChangePayload, MessagePayload, MessagesPayload
from modules.roles import state

#: Пачечные замены: во «после» — только id убранных, метки убранных — в «перед».
PACK_BEFORE_EVENTS = ('before_kernel_replace_feed_range_atomic', 'before_kernel_replace_messages_by_meta_atomic',
                      'before_kernel_replace_messages_by_indexes_atomic',
                      'before_kernel_cas_replace_feed_range_atomic',
                      'before_kernel_cas_replace_messages_by_meta_atomic',
                      'before_kernel_cas_replace_messages_by_indexes_atomic')


def parse_markers(items):
    """Элементы настройки `[grants_changed].markers` → кортеж `(ключ, значение или None)`; `ключ` — есть ключ,
    `ключ=значение` — ключ с этим значением. Пустой элемент — `ValueError` с причиной."""
    markers = []
    for item in items:
        key, sign, value = str(item).partition('=')
        key = key.strip()
        if not key or (sign and not value.strip()):
            raise ValueError(f'[grants_changed].markers: элемент {item!r} — `ключ` или `ключ=значение`')
        markers.append((key, value.strip() if sign else None))
    return tuple(markers)


def _marked(message):
    for key, expected in state.MARKERS:
        found, value = message.meta.find_visible(key)
        if found and (expected is None or str(value) == expected):
            return True
    return False


def _marker_key_changed(changes):
    keys = {key for key, _expected in state.MARKERS}
    return any(change.name in keys for change in changes)


def _active(ctx):
    return state.EVENTS is not None and not state.EVENTS.quiet() and not ctx.kernel_is_snapshot_loading_atomic()


def on_feed_changed(payload):
    """«После» добавлений, вставок, удалений и правок сообщений лент."""
    ctx = state.CTX
    if not _active(ctx):
        return None
    if isinstance(payload, MessagesPayload):
        for activity_id, message in payload.items:
            if _marked(message):
                state.EVENTS.touch(ctx, activity_id)
    elif isinstance(payload, MessagePayload):
        if payload.message is not None and _marked(payload.message):
            state.EVENTS.touch(ctx, payload.activity_id)
    elif isinstance(payload, MessageChangePayload):
        if payload.message is not None and (_marked(payload.message) or _marker_key_changed(payload.meta_changes)):
            state.EVENTS.touch(ctx, payload.activity_id)
    return None


def on_pack_replacing(payload):
    """«Перед» пачечной заменой: убираемые сообщения ещё в ленте — их метки видны."""
    ctx = state.CTX
    if not _active(ctx) or not isinstance(payload, MessagesPayload) or payload.activity_id is None:
        return None
    for message_id in payload.message_ids:
        if _marked(ctx.kernel_get_message_atomic(payload.activity_id, message_id)):
            state.EVENTS.touch(ctx, payload.activity_id)
            return None
    return None
