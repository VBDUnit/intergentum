# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общее тулов подсказок: аргументы, разбор, мягкий кэп (арх §7а).

Кто «я» у тула «себе» — эмиттер инструментальной активности (арх §7: подделать нельзя). Число раз и частота — текстом
с разбором (решение владельца 02.11). Минимальные периоды — только у тулов (оператора не касаются)."""
from kernel.entities.activity import AgentActivity
from kernel.entities.identifiers import AgentActivityId, Identifier, IdentifierError, MessageId
from kernel.notifications import SEVERITY_INFO
from kernel.render import VARIANTS_ONLY
from kernel.tools import ToolArgument
from modules.hints import declarations as decl
from modules.hints import prose, state, texts

GROUP = 'hints'
GROUP_ADMIN = 'hints_admin'
DEFAULT_TIMEOUT = 60


def argument(name, ru, en, *, optional=False):
    return ToolArgument(name, 'text', {'ru': ru, 'en': en}, optional=optional)


def me():
    return state.CTX.kernel_get_current_activity_atomic()


def caller_agent():
    """Агент, позвавший тул (эмиттер своей инструментальной активности), либо `None`."""
    activity = state.CTX.kernel_find_activity_atomic(me().emitter_id)
    return activity if isinstance(activity, AgentActivity) else None


def parse_activity(value):
    try:
        return Identifier.parse(value.strip() if isinstance(value, str) else str(value), expected=AgentActivityId), None
    except IdentifierError:
        return None, texts.refusal('bad_id', text=value)


def target_in_room(value):
    """Цель тулов `_for`: агент в комнате вызвавшего (арх §7б) → `(цель, вызвавший, отказ)`."""
    caller = caller_agent()
    if caller is None:
        return None, None, texts.refusal('no_agent')
    target_id, refusal = parse_activity(value)
    if refusal is not None:
        return None, None, refusal
    target = state.CTX.kernel_find_activity_atomic(target_id)
    if not isinstance(target, AgentActivity):
        return None, None, texts.refusal('no_agent')
    if target.room_id != caller.room_id:
        return None, None, texts.refusal('outside', target=target_id.value)
    return target, caller, None


def parse_every(value):
    """→ `(текст для деклараций, отказ)`; минимальные периоды тулов (арх §13)."""
    parsed = prose.parse_every(value)
    if parsed is None:
        return None, texts.refusal('bad_every', value=value)
    kind, count = parsed
    limits = state.SETTINGS.limits
    minimum = {prose.EVERY_MESSAGES: limits.min_every_messages, prose.EVERY_MINUTES: limits.min_every_minutes,
               prose.EVERY_KTOKENS: limits.min_every_ktokens}[kind]
    if count < minimum:
        return None, texts.refusal('too_often', limit=minimum, unit=texts.text(f'unit_{kind}'))
    return f'{count} {kind}', None


def parse_scope(value, default=prose.SCOPE_ME):
    if value is None or not value.strip():
        return default, None
    scope = value.strip()
    if scope not in prose.SCOPES:
        return None, texts.refusal('bad_scope', value=value)
    return scope, None


def parse_times(value, default):
    """→ `(число | None — без конца, отказ)`; не задано — умолчание настроек (0 — без конца)."""
    if value is None or not value.strip():
        return (default or None), None
    text = value.strip()
    if not text.isascii() or not text.isdigit() or int(text) < 1:
        return None, texts.refusal('bad_times', value=value)
    return int(text), None


def declarations_in(agent_id, by=None):
    """Декларации в собственной ленте агента; `by` — только поставленные этим постановщиком."""
    out = []
    for item in decl.collect(state.CTX, agent_id):
        if not item.own:
            continue
        if by is not None and decl.meta_value(item.message, decl.BY_KEY) != by.value:
            continue
        out.append(item)
    return out


def short_list(items):
    return '; '.join(f'{item.message.id.value} «{item.parsed.text[:40]}»' for item in items) or '—'


def softcap(count, phrase_target=None):
    """Мягкий кэп (арх §7а) → `None` (ставить) или текст ответа. До мягкого порога — молча; между порогами — бросок
    случайностью ядра против растущей вероятности; с жёсткого — честный отказ без «ты уверен?»."""
    ctx = state.CTX
    cap = state.SETTINGS.softcap
    if count < cap.soft:
        return None
    if count >= cap.hard:
        return 'hard'
    chance = (count - cap.soft + 1) / (cap.hard - cap.soft + 1)
    passed = ctx.kernel_random_float_atomic() >= chance
    ctx.kernel_notify_atomic(SEVERITY_INFO, 'hints.softcap_refused' if not passed else 'hints.softcap_passed',
                             f'reminders {count}, refusal chance {chance:.2f}, passed {passed}')
    return None if passed else 'soft'


def resistance(items):
    """Рандомизированная фраза-сопротивление со списком напоминаний (рендер вне замка — тело тула)."""
    ctx = state.CTX
    phrases = state.SETTINGS.softcap.phrases or ['You already have <count> reminders: <list>.']
    template = phrases[ctx.kernel_random_below_atomic(len(phrases))]
    rendered = ctx.kernel_try_render_text_non_atomic(template, None, VARIANTS_ONLY) or template
    return rendered.replace('<count>', str(len(items))).replace('<list>', short_list(items))


def parse_declaration(value):
    try:
        return Identifier.parse(value.strip() if isinstance(value, str) else str(value), expected=MessageId), None
    except IdentifierError:
        return None, texts.refusal('bad_id', text=value)
