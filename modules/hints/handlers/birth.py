# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Печать при создании агента (решение владельца 06.11) и запуск тикера часов.

Печать кладётся не при рождении, а на первом поводе — первом сообщении агенту не от него: агент без задачи сам по
себе не заговорит (печать при рождении — сообщение не от агента, инференс ответил бы на него). Встаёт в начало ленты:
модель ленту ещё не видела, префиксный кеш ломать нечему, и печать (системный промпт, дата) стоит до задачи.

Под замком: только готовый текст из кеша часов (рендер здесь запрещён) и постановка перерендера кеша."""
from modules.hints import clock
from modules.hints import declarations as decl
from modules.hints import state


def _needs_print(ctx, agent_id):
    """Печати в ленте нет и агент ещё не отвечал. Проход с начала ленты до первой печати или первого своего
    сообщения: у живого агента это первые сообщения ленты; агент, отвечавший до появления печати (влит из снимка
    старой сборки), печать не получает — вставка в начало сломала бы кеш провайдера."""
    length = ctx.kernel_get_feed_length_atomic(agent_id)
    for index in range(length):
        message = ctx.kernel_get_message_at_atomic(agent_id, index)
        if decl.meta_value(message, decl.CLOCK_KEY) is True or message.author == agent_id:
            return False
    return True


def print_on_first_occasion(ctx, activity):
    """Повод уже проверен: агент, автор не он, не служебное, не в скоупе. Печать — в начало ленты."""
    if not _needs_print(ctx, activity.id):
        return
    text = clock.creation_text()
    clock.request_refresh(ctx)
    if not text:
        return
    with decl.service_scope(activity):
        ctx.kernel_insert_message_at_atomic(activity.id, 0, decl.clock_message(text))


def on_all_modules_loaded(payload):
    """Запуск тикера часов (задачу модуля можно ставить только загруженному модулю)."""
    ctx = state.CTX
    if ctx is None or state.TICKER is not None:
        return None
    state.TICKER = ctx.kernel_spawn_task_non_atomic(clock.run_async, name='hints: clock')
    return None
