# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Рефлекс пересылки по шагам (арх, справочный блок §3; ТЗ 2.4 часть II §2.4–§2.5). Всё — внутри синхронного
обработчика «перед удалением», под замком уже идущей операции удаления: лента умирающей ещё в реестре и заморожена.

Порядок: последнее непустое (или заглушка) → захват `forward_group` → `auto_import_mark` → одна мутация чужой ленты:
замена слота у непосредственного эмиттера либо добавление ближайшему живому предку (с пометкой эскалации, если это не
эмиттер). Идемпотентность внутри вызова — набор id уже взятых сообщений: сообщение пересылается, только если ещё не
пересылалось; между событиями состояния нет."""
from kernel.entities.activity import ToolActivity
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.entities.predicates import (COND_EQUALS, COND_EXISTS, KIND_EMPTY, KIND_NON_EMPTY, MessagePredicate,
                                        SearchOptions)
from kernel.notifications import SEVERITY_INFO

ANSWER_KEY = 'answer'
NO_FORWARD_KEY = 'no_forward'
COMPRESS_DISABLE_KEY = 'compress.disable'
ESCALATION_KEY = 'escalated_from_chain'
FORWARD_GROUP_KEY = 'forward_group'
IMPORT_KEY = 'import'
AUTO_IMPORT_MARK_KEY = 'auto_import_mark'
#: Чьё это последнее слово (ТЗ контракта вызова §3.4; концепт 020: автор пересланного не меняется, родословная — в
#: мете): id умирающей на каждом пересланном; читатель — инференс (подпись отправителя).
FROM_KEY = 'inference.from'
GROUP_SEPARATOR = '\n'

#: Последнее непустое — только своя лента, с конца.
LAST_NON_EMPTY = MessagePredicate(kind=KIND_NON_EMPTY)
OWN_FEED_BACKWARDS = SearchOptions(stop_at_start=True, backwards=True)
#: Помеченные `forward_group` — вся своя лента сверху вниз (порядок первого появления групп).
MARKED = MessagePredicate(meta_key=FORWARD_GROUP_KEY, meta_condition=COND_EXISTS)
OWN_FEED_FORWARD = SearchOptions(stop_at_start=True, backwards=False)
#: Слот — только лента непосредственного эмиттера, с конца (свежие вызовы внизу).
EMITTER_FEED_BACKWARDS = SearchOptions(skip_start=True, stop_at_emitter=True, backwards=True)


def slot_predicate(author_id):
    """Канон слота (концепт пересылки, 110 §1): 0 чанков + `answer=true` + автор — умирающая активность."""
    return MessagePredicate(author=author_id, meta_key=ANSWER_KEY, meta_condition=COND_EQUALS, meta_value=True,
                            kind=KIND_EMPTY)


def _last_forwardable(ctx, dying_id):
    """Последнее непустое сообщение своей ленты без `no_forward` (арх §3 п.1, v26.57: служебные сообщения любых
    модулей — регулировки, справки, напоминания — ответом не уходят; кто их писал, пересылка не знает). Одним
    предикатом ядра «нет ключа» не выразить — непустые собираются с конца и первое без метки берётся здесь."""
    for _activity_id, message in ctx.kernel_collect_messages_ascending_atomic(dying_id, LAST_NON_EMPTY,
                                                                              OWN_FEED_BACKWARDS):
        found, value = message.meta.find_visible(NO_FORWARD_KEY)
        if not (found and value is True):
            return message
    return None


def deliver(ctx, dying_id, settings, stub_text):
    """Доставить последнее сообщение умирающей `dying_id`; вернуть `(куда, id сообщения)` либо `None` — некуда."""
    dying = ctx.kernel_get_activity_atomic(dying_id)
    taken = set()
    found = _last_forwardable(ctx, dying_id)
    if found is not None:
        last = found
        taken.add(last.id)
        chunks = list(last.chunks_non_atomic())
        author = last.author
    else:
        last = None
        chunks = [TextChunk(stub_text(ctx))]
        author = dying_id
    chunks.extend(_group_chunks(ctx, dying_id, taken, settings.forward_group.heading_format))
    source = Message(tuple(chunks), author=author)
    carried = _carry_whitelist(last, source, settings.meta_whitelist)
    source.meta.set(AREA_GLOBAL, FROM_KEY, dying_id.value)
    _auto_import(ctx, dying, source)
    slot = ctx.kernel_find_message_ascending_atomic(dying_id, slot_predicate(dying_id), EMITTER_FEED_BACKWARDS)
    if slot is not None:
        emitter_id, message = slot
        _report_conflicts(ctx, message, carried)
        delivered = ctx.kernel_replace_or_add_message_atomic(emitter_id, message.id, source)
        # Протокольная пара `compress.disable` (концепт 110 §10): +1 распознавателя при создании слота снимается здесь,
        # на самом слоте, атомарным декрементом — чужие держатели ключа (числом или скоупом) не трогаются.
        found, disable = message.meta.try_get(AREA_GLOBAL, COMPRESS_DISABLE_KEY)
        if found and isinstance(disable, int) and not isinstance(disable, bool) and disable > 0:
            message.meta.decrement(AREA_GLOBAL, COMPRESS_DISABLE_KEY)
        return emitter_id, delivered
    target = ctx.kernel_find_live_emitter_atomic(dying_id)
    if target is None:
        return None
    if target != dying.emitter_id:
        source.meta.set(AREA_SEMILOCAL, ESCALATION_KEY, _dead_chain(dying, target))
    return target, ctx.kernel_add_message_atomic(target, source)


def _group_chunks(ctx, dying_id, taken, heading_format):
    """Чанки помеченных сообщений группами по значению метки в порядке первого появления; уже взятые — мимо. Помеченное
    без чанков (пустой слот, который так и не заполнился) пересылать нечего — ни заголовка, ни разделителя."""
    groups = {}
    for _activity_id, message in ctx.kernel_collect_messages_ascending_atomic(dying_id, MARKED, OWN_FEED_FORWARD):
        if message.id in taken:
            continue
        taken.add(message.id)
        chunks = message.chunks_non_atomic()
        if not chunks:
            continue
        _found, name = message.meta.find_visible(FORWARD_GROUP_KEY)
        groups.setdefault(str(name), []).append(chunks)
    out = []
    for name, parts in groups.items():
        out.append(TextChunk(heading_format.format(name=name)))
        for index, chunks in enumerate(parts):
            if index:
                out.append(TextChunk(GROUP_SEPARATOR))
            out.extend(chunks)
    return out


def _carry_whitelist(last, source, whitelist):
    """Глобальные ключи белого списка из меты последнего сообщения — в источник; вернуть перенесённые пары."""
    carried = []
    if last is None:
        return carried
    for key in whitelist:
        found, value = last.meta.try_get(AREA_GLOBAL, key)
        if found:
            source.meta.set(AREA_GLOBAL, key, value)
            carried.append((key, value))
    return carried


def _report_conflicts(ctx, slot, carried):
    """Конфликт ключа белого списка с уже стоящим у слота — INFO и замена (слияние перепишет)."""
    for key, value in carried:
        found, current = slot.meta.try_get(AREA_GLOBAL, key)
        if found and current != value:
            ctx.kernel_notify_atomic(SEVERITY_INFO, 'forwarding.meta_conflict',
                                     f'слот {slot.id.value}: ключ меты «{key}» уже стоит — заменён значением пересылаемого')


def _auto_import(ctx, dying, source):
    """`auto_import_mark` тула умершей → `import` источника, если тот пуст; тул снят — шаг пропускается."""
    if not isinstance(dying, ToolActivity) or dying.tool_name is None:
        return
    if source.meta.try_get(AREA_GLOBAL, IMPORT_KEY)[0] or not ctx.kernel_tool_exists_atomic(dying.tool_name):
        return
    mark = dict(ctx.kernel_get_tool_info_atomic(dying.tool_name).meta).get(AUTO_IMPORT_MARK_KEY)
    if mark is not None:
        source.meta.set(AREA_GLOBAL, IMPORT_KEY, mark)


def _dead_chain(dying, target):
    """Идентификаторы (строками) всех, через кого прошло сообщение: от непосредственного эмиттера вверх до
    получателя, не включая его; все они мертвы — живой был бы получателем."""
    chain = []
    for card in reversed(dying.lineage):
        if card.activity_id == target:
            break
        chain.append(card.activity_id.value)
    return chain
