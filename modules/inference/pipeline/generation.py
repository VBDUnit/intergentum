# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Задача генерации (арх §6.2, канон v26.55; ТЗ 2.2 §2.5): по кругу, пока гейт взводил перепроверку, — выбор
провайдера → снимок ленты → сборка (хвост-ассистент — генерации нет) → тройка актов → запись ответа → М-5.

Задача — вне замка ядра; мутации ленты — одиночные атомарные операции. Одна задача на агента (замок `state.LOCKS`):
конец круга снимает замок либо, если гейт взвёл перепроверку, переоценивает ленту заново по актуальному состоянию.
Удаление агента отменяет задачу (обработчик «перед удалением»): поток закрывается `abort`, в мёртвую ленту не пишем.
Ответ внешнего мира (`OSError` из акта) — обрыв с пометкой `inference.interrupted` и оповещением; ретраи — этап Б.
Четыре момента замера (арх §9.3) — отправка, порция, финал, обрыв — пишут банк метрик агента и зовут публичные
события (арх §8а) в своих точках: `before_send` до `begin`, `after_send` — `begin` удался, `before_receive` — первая
порция, `after_receive_completed` / `after_receive_interrupted` — конец."""
import asyncio

from kernel.notifications import SEVERITY_DEBUG, SEVERITY_ERROR, SEVERITY_WARNING
from modules.inference import state
from modules.inference.build import request as request_builder
from modules.inference.metrics import bank
from modules.inference.pipeline import gate
from modules.inference.pipeline.answer import AnswerWriter
from modules.inference.providers import knowledge
from modules.inference.providers.families import base as families
from modules.inference.public import events

BEGIN = 'inference.generation.begin'
NEXT = 'inference.generation.next'
FINISH = 'inference.generation.finish'
MODE_COMPLETED = 'completed'
MODE_ABORT = 'abort'
FINISH_LENGTH = 'length'
#: Причины обрыва в событии `after_receive_interrupted` (арх §8а): сеть, сторож, отмена, смерть движка.
REASON_NETWORK = 'network'
REASON_WATCHDOG = 'watchdog'
REASON_CANCELLED = 'cancelled'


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
    stamp = provider.stamp(model)
    common = {'activity_id': agent_id, 'provider': provider.name, 'model': model}
    send = _sent(ctx, agent_id, stamp, request, messages, anchor, common)
    if send is None:
        return
    events.publish(ctx, events.BEFORE_SEND, send)
    options = {'chunk_tokens': state.SETTINGS.generation.chunk_tokens, 'streaming': provider.streaming,
               'extra': provider.extra}
    begin = ctx.kernel_get_act_atomic(BEGIN)
    talon = (await begin.run_async(provider.family, provider.dialect, provider.base_url, model,
                                   serialize(request), options, provider.token)).value
    meter = bank.Meter(ctx, provider.name, model, bank.now(ctx))
    events.publish(ctx, events.AFTER_SEND, {**send, 'sent_at': meter.started})
    writer = AnswerWriter(ctx, agent_id, stamp, anchor)
    context_tokens = sum(send['tokens'][part] for part in ('tools', 'system', 'messages'))
    mode = MODE_ABORT
    try:
        step = ctx.kernel_get_act_atomic(NEXT)
        while True:
            portion = (await step.run_async(talon)).value
            meter.portion(portion['events'], bank.now(ctx))
            if not ctx.kernel_activity_exists_atomic(agent_id):
                return
            received = writer.message_id is not None
            writer.apply(portion['events'])
            if not received and writer.message_id is not None:
                events.publish(ctx, events.BEFORE_RECEIVE, {**common, 'message_id': writer.message_id,
                                                            'ttft_ms': meter.ttft_ms})
            if portion['done']:
                break
        mode = MODE_COMPLETED
        passport = meter.passport(bank.now(ctx))
        writer.finish(passport)
        _closed(ctx, agent_id, stamp, passport, context_tokens, interrupted=False)
        events.publish(ctx, events.AFTER_RECEIVE_COMPLETED, {**common, 'message_id': writer.message_id,
                                                             'usage': passport})
    except OSError as error:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'inference.stream_interrupted',
                                 f'поток генерации оборван ответом мира: {type(error).__name__} (агент {agent_id.value})')
        _interrupted(ctx, agent_id, stamp, meter, writer, common, context_tokens, REASON_NETWORK)
    except asyncio.CancelledError:
        _interrupted(ctx, agent_id, stamp, meter, writer, common, context_tokens, REASON_CANCELLED)
        raise
    finally:
        await ctx.kernel_get_act_atomic(FINISH).run_async(talon, mode)


def _sent(ctx, agent_id, stamp, request, messages, anchor, common):
    """Момент (а) — отправка: ссылки и счётчики сборки, новизна против прошлой отправки, запись в банк. Агента уже нет —
    `None` (банк, заведённый после удаления агента, снимается тут же: обработчик удаления его уже не увидит)."""
    at = bank.now(ctx)
    refs, counts = bank.sent_refs(ctx, request, messages, anchor)
    found, previous = state.BANKS.try_get(agent_id)
    novelty = bank.novelty(previous.last_send if found else None, refs, at)
    state.BANKS.update_or_remove(agent_id, lambda found, old: (True, bank.with_send(old if found else None, stamp,
                                                                                    refs, counts, at)))
    if not ctx.kernel_activity_exists_atomic(agent_id):
        state.BANKS.try_remove(agent_id)
        return None
    return {**common, 'messages': messages, 'tokens': counts, 'novelty': novelty,
            'cache_prediction': {'value': None, 'accuracy': bank.ABSENT}, 'timestamp': at}


def _closed(ctx, agent_id, stamp, passport, context_tokens, *, interrupted):
    """Моменты (в)/(г): паспорт — в банк агента (если агент ещё есть), кольца разреза, счётчики."""
    ring = state.SETTINGS.metrics.averager_count
    length_hit = passport.get('finish') == FINISH_LENGTH
    state.BANKS.update_or_remove(agent_id, lambda found, old: (
        (True, bank.with_generation(old, stamp, passport, context_tokens, interrupted=interrupted,
                                    length_hit=length_hit, ring_size=ring)) if found else (False, None)))


def _interrupted(ctx, agent_id, stamp, meter, writer, common, context_tokens, reason):
    """Обрыв: дописанное остаётся, паспорт с накопленным (заплачено же) и причиной, М-5, событие обрыва."""
    passport = {**meter.passport(bank.now(ctx)), 'interrupted_by': reason}
    if ctx.kernel_activity_exists_atomic(agent_id):
        writer.finish(passport, interrupted=True)
    _closed(ctx, agent_id, stamp, passport, context_tokens, interrupted=True)
    state.PROVIDER_STATS.update_or_remove(meter.provider, lambda found, old: (
        True, {**(old if found else {}), 'failures': (old.get('failures', 0) if found else 0) + 1}))
    events.publish(ctx, events.AFTER_RECEIVE_INTERRUPTED, {**common, 'message_id': writer.message_id,
                                                           'usage': passport, 'reason': reason})
