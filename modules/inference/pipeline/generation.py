# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Задача генерации (арх §6.2, канон v26.55; ТЗ 2.2 §2.5): по кругу, пока гейт взводил перепроверку, — выбор
провайдера → снимок ленты → сборка (хвост-ассистент — генерации нет) → тройка актов → запись ответа → М-5.

Задача — вне замка ядра; мутации ленты — одиночные атомарные операции. Одна задача на агента (замок `state.LOCKS`):
конец круга снимает замок либо, если гейт взвёл перепроверку, переоценивает ленту заново по актуальному состоянию.
Удаление агента отменяет задачу (обработчик «перед удалением»): поток закрывается `abort`, в мёртвую ленту не пишем.
Ответ внешнего мира (`OSError` из акта) — обрыв с пометкой `inference.interrupted` и оповещением; ретраи — этап Б."""
import asyncio

from kernel.notifications import SEVERITY_DEBUG, SEVERITY_ERROR, SEVERITY_WARNING
from modules.inference import state
from modules.inference.build import request as request_builder
from modules.inference.pipeline import gate
from modules.inference.pipeline.answer import AnswerWriter
from modules.inference.providers import knowledge
from modules.inference.providers.families import base as families

BEGIN = 'inference.generation.begin'
NEXT = 'inference.generation.next'
FINISH = 'inference.generation.finish'
MODE_COMPLETED = 'completed'
MODE_ABORT = 'abort'


async def run(ctx, agent_id, token):
    try:
        while True:
            await _generate(ctx, agent_id)
            if not _release(agent_id):
                break
    finally:
        state.TASKS.update_or_remove(agent_id, lambda found, value: (False, None) if found and value[0] is token
                                     else (found, value))
        state.LOCKS.update_or_remove(agent_id, lambda found, value: (False, None) if found and value == state.BUSY
                                     else (found, value))


def _release(agent_id):
    """Конец круга: перепроверка взведена — снова занять и переоценить; иначе снять замок."""
    _found, previous = state.LOCKS.update_or_remove(
        agent_id, lambda found, value: (True, state.BUSY) if value == state.RECHECK else (False, None))
    return previous == state.RECHECK


async def _generate(ctx, agent_id):
    if not gate.wants_generation(ctx, agent_id):
        return
    activity = ctx.kernel_get_activity_atomic(agent_id)
    provider, model = state.PROVIDERS.select(activity)
    if provider is None:
        ctx.kernel_notify_atomic(SEVERITY_ERROR, 'inference.provider_unavailable',
                                 f'инференс не настроен: {model}; запустите LM Studio или выберите провайдера')
        return
    quirks = state.DIALECTS.get(provider.dialect)
    serialize = families.serializer(provider.family)
    if quirks is None or serialize is None:
        ctx.kernel_notify_atomic(SEVERITY_ERROR, 'inference.provider_unavailable',
                                 f'провайдер «{provider.name}»: семейство {provider.family} / диалект '
                                 f'{provider.dialect} не поддержаны этой сборкой модуля')
        return
    info = knowledge.model_info(state.SETTINGS, quirks, model)
    messages = ctx.kernel_get_feed_snapshot_non_atomic(agent_id).messages
    request, reason, anchor = request_builder.build(ctx, messages, agent_id, provider, model, quirks, info,
                                                    state.SETTINGS)
    if request is None:
        ctx.kernel_notify_atomic(SEVERITY_DEBUG, 'inference.trailing_assistant_skipped',
                                 f'генерация не нужна: {reason} (агент {agent_id.value})')
        return
    options = {'chunk_tokens': state.SETTINGS.generation.chunk_tokens, 'streaming': provider.streaming,
               'extra': provider.extra}
    begin = ctx.kernel_get_act_atomic(BEGIN)
    talon = (await begin.run_async(provider.family, provider.dialect, provider.base_url, model,
                                   serialize(request), options, provider.token)).value
    writer = AnswerWriter(ctx, agent_id, provider.stamp(model), anchor)
    usage = None
    mode = MODE_ABORT
    try:
        step = ctx.kernel_get_act_atomic(NEXT)
        while True:
            portion = (await step.run_async(talon)).value
            for event in portion['events']:
                if event.get('kind') == 'finish':
                    usage = {'finish': event.get('reason'), **dict(event.get('usage') or {})}
            if not ctx.kernel_activity_exists_atomic(agent_id):
                return
            writer.apply(portion['events'])
            if portion['done']:
                break
        mode = MODE_COMPLETED
        writer.finish(usage)
    except OSError as error:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'inference.stream_interrupted',
                                 f'поток генерации оборван ответом мира: {type(error).__name__} (агент {agent_id.value})')
        if ctx.kernel_activity_exists_atomic(agent_id):
            writer.finish(usage, interrupted=True)
    except asyncio.CancelledError:
        if ctx.kernel_activity_exists_atomic(agent_id):
            writer.finish(usage, interrupted=True)
        raise
    finally:
        await ctx.kernel_get_act_atomic(FINISH).run_async(talon, mode)
