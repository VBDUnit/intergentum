# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Этаж 3 — давление (арх, справочный блок §4–§6; ТЗ фазы 3 §2, §6).

**Напоминания — три независимых броска** на каждом поводе (сообщение агенту не от него самого): вставлять ли (кривая
вероятности от максимальной безнадёжности), какой силы (веса слабых / средних / сильных по безнадёжности,
нормированные в точке), какой текст (готовая строка банка группы). Тройной рандом душит привыкание по построению.
Нет бюджета — словарь безнадёжностей пуст — политика молчит.

Повод и вставка — общее правило напоминаний (ТЗ §2): лента агента; автор — не он; агент не в скоупе
`inference.disable`; после сообщения в ленте только служебные (`no_forward`); вставка — под скоупом
`inference.disable` (гейт инференса не ставит генерацию; чужие модули не считают её поводом), автор `None`, метки
`budget_control.reminder` и `no_forward`. Рендер под замком запрещён — банки готовятся в `init`.

**Завершения** — дискретные пороги по сырой безнадёжности, по умолчанию выключены; антидубль — отметка в мете агента
до сброса статьи-триггера (сравнение с её `reset_at`). **Смена провайдера по умолчанию** — по голым складываемым
статьям, по умолчанию выключена (решение владельца 02.11)."""
import os
import tomllib

from kernel.action_context import FRAME_ATOMIC_OPERATION
from kernel.activities import FEED_INSERTED, MessageChangePayload, added_messages, feed_changes
from kernel.entities.activity import AgentActivity
from kernel.entities.chunks import TextChunk
from kernel.modules import FUNCTION_ATOMIC
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.notifications import SEVERITY_WARNING
from kernel.render import VARIANTS_ONLY
from modules.budget_control import articles, schema, state

GROUPS = ('weak', 'medium', 'strong')
REMINDER_KEY = 'budget_control.reminder'
FINISHED_KEY = 'budget_control.finished'
NO_FORWARD_KEY = 'no_forward'
INFERENCE_DISABLE_KEY = 'inference.disable'
ANSWER_KEY = 'answer'
CHOOSE_DEFAULT = 'inference_choose_default_provider'
TEARDOWN_OPERATIONS = frozenset(('activities.delete_room', 'activities.delete_room_if_exists'))
FALLBACK = 'Keep it lean: lead with the result and skip the recap — and finish the task.'


# --- банки ---


def load_banks(ctx, folder):
    """Готовые строки групп из банка (вне замка, в `init`): файл — синхронным актом, варианты — рендером ядра."""
    path = os.path.join(folder, state.SETTINGS.reminders.banks_path)
    try:
        raw = ctx.kernel_get_act_atomic('fs.file.read').run(path).value
    except FileNotFoundError:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'budget_control.config_invalid', f'reminder banks not found: {path}')
        return {}
    templates = tomllib.loads(raw.decode('utf-8'))
    banks = {}
    count = max(1, state.SETTINGS.reminders.variants_per_template)
    for group in GROUPS:
        lines = []
        for template in templates.get(group, ()):
            for _ in range(count):
                text = ctx.kernel_try_render_text_non_atomic(template, None, VARIANTS_ONLY)
                if text and text not in lines:
                    lines.append(text)
        banks[group] = tuple(lines)
    minimum = {'weak': 20, 'medium': 40, 'strong': 80}
    for group, need in minimum.items():
        if len(templates.get(group, ())) < need:
            ctx.kernel_notify_atomic(SEVERITY_WARNING, 'budget_control.config_invalid',
                                     f'bank {group} has {len(templates.get(group, ()))} templates, at least {need} are '
                                     f'expected')
    return banks


# --- кривые ---


def curve(points, x):
    """Монотонная кусочно-линейная интерполяция по точкам [x, y]; за краями — крайние значения."""
    points = sorted((float(p[0]), float(p[1])) for p in points if len(p) == 2)
    if not points:
        return 0.0
    if x <= points[0][0]:
        return points[0][1]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x <= x1:
            return y0 if x1 == x0 else y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return points[-1][1]


def pick_group(ctx, value):
    settings = state.SETTINGS.reminders
    weights = [max(0.0, curve(getattr(settings, f'{group}_curve'), value)) for group in GROUPS]
    total = sum(weights)
    if total <= 0:
        return 'weak'
    roll = ctx.kernel_random_float_atomic() * total
    for group, weight in zip(GROUPS, weights):
        if roll < weight:
            return group
        roll -= weight
    return GROUPS[-1]


def _line(ctx, group):
    lines = state.BANKS.get(group) or ()
    return lines[ctx.kernel_random_below_atomic(len(lines))] if lines else FALLBACK


# --- повод ---


def _in_teardown(ctx):
    return any(frame.kind == FRAME_ATOMIC_OPERATION and frame.entity in TEARDOWN_OPERATIONS
               for frame in ctx.kernel_get_action_context_atomic())


def _meta(message, key):
    found, value = message.meta.find_visible(key)
    return value if found else None


def _is_last(ctx, agent_id, message):
    index = ctx.kernel_get_feed_length_atomic(agent_id) - 1
    while index >= 0:
        current = ctx.kernel_get_message_at_atomic(agent_id, index)
        if current.id == message.id:
            return True
        if _meta(current, NO_FORWARD_KEY) is not True:
            return False
        index -= 1
    return False


def _service_message(text, key):
    message = Message((TextChunk(text),))
    message.meta.set(AREA_SEMILOCAL, key, True)
    message.meta.set(AREA_GLOBAL, NO_FORWARD_KEY, True)
    return message


def consider(ctx, agent_id, message):
    agent = ctx.kernel_find_activity_atomic(agent_id)
    if not isinstance(agent, AgentActivity) or message.author == agent_id or _meta(message, NO_FORWARD_KEY) is True:
        return
    if agent.meta.is_in_scope(AREA_GLOBAL, INFERENCE_DISABLE_KEY) or not _is_last(ctx, agent_id, message):
        return
    found = articles.hopelessness(ctx, agent)
    if not found:
        return                                           # нет бюджета — тонкий намёк отстать
    worst = max(found.values())
    finish = state.SETTINGS.finish
    if finish.hard_threshold > 0 and worst >= finish.hard_threshold and _mark_finished(agent, 'hard'):
        _hard_finish(ctx, agent)
        return
    if finish.polite_threshold > 0 and worst >= finish.polite_threshold and _mark_finished(agent, 'polite'):
        _insert(ctx, agent, message, finish.polite_message or FALLBACK, FINISHED_KEY)
        return
    if not state.SETTINGS.reminders.enabled:
        return
    if ctx.kernel_random_float_atomic() >= curve(state.SETTINGS.reminders.probability_curve, worst):
        return                                           # бросок №1: не выпало
    group = pick_group(ctx, worst)                       # бросок №2: сила
    _insert(ctx, agent, message, _line(ctx, group), REMINDER_KEY)  # бросок №3: текст


def _insert(ctx, agent, occasion, text, key):
    with agent.meta.scope(AREA_GLOBAL, INFERENCE_DISABLE_KEY):
        ctx.kernel_insert_message_after_atomic(agent.id, occasion.id, _service_message(text, key))


def _mark_finished(agent, kind):
    """Антидубль дискретной реакции: отметка в мете агента (до сброса статьи — полулокальный ключ этого модуля)."""
    found, value = agent.meta.try_get(AREA_SEMILOCAL, f'{FINISHED_KEY}.{kind}')
    if found and value:
        return False
    agent.meta.set(AREA_SEMILOCAL, f'{FINISHED_KEY}.{kind}', True)
    return True


def _hard_finish(ctx, agent):
    """Жёсткое завершение — ручка ядра удаления (не тул); эпитафия — в ленту комнаты агента."""
    room = ctx.kernel_find_activity_atomic(agent.room_id)
    if room is not None and state.SETTINGS.finish.hard_message:
        ctx.kernel_add_message_atomic(room.id, _service_message(
            f'{agent.id.value}: {state.SETTINGS.finish.hard_message}', FINISHED_KEY))
    ctx.kernel_delete_activity_atomic(agent.id)


def on_message_added(payload):
    ctx = state.CTX
    if ctx is None or not state.SETTINGS.metrics.enabled or _in_teardown(ctx):
        return None
    if isinstance(payload, MessageChangePayload):
        message = payload.message
        if message is not None and _meta(message, ANSWER_KEY) is True and message.chunk_count_non_atomic():
            consider(ctx, payload.activity_id, message)
        return None
    last = {}
    for activity_id, message in added_messages(payload):
        last[activity_id] = message
    for activity_id, message in last.items():
        consider(ctx, activity_id, message)
    return None


def on_message_inserted(payload):
    ctx = state.CTX
    if ctx is None or not state.SETTINGS.metrics.enabled or _in_teardown(ctx):
        return None
    for activity_id, change in feed_changes(payload):
        if change.kind == FEED_INSERTED and change.message is not None:
            consider(ctx, activity_id, change.message)
    return None


# --- смена провайдера по умолчанию (реакция 6), рождение агента ---


def on_agent_created(payload):
    """Новорождённый агент: голые складываемые статьи → провайдер по умолчанию из маппинга (выключено по умолчанию;
    живым — ничего: глобальная читается только при выборе провайдера новому агенту)."""
    ctx = state.CTX
    policy = state.SETTINGS.provider if state.SETTINGS is not None else None
    if ctx is None or policy is None or not policy.enabled or not policy.mapping or payload.restored:
        return None
    agent = ctx.kernel_find_activity_atomic(payload.activity_id)
    if not isinstance(agent, AgentActivity):
        return None
    bare = {article: value for article, value in articles.hopelessness(ctx, agent).items()
            if articles.split(article)[0] is None and articles.split(article)[1] in _additive_units()}
    if not bare:
        return None
    worst = max(bare.values())
    chosen = None
    for threshold, provider in sorted(((float(k), v) for k, v in policy.mapping.items())):
        if worst >= threshold:
            chosen = provider
    if chosen is not None and ctx.kernel_module_exists_atomic('inference'):
        functions = ctx.kernel_get_module_public_functions_atomic('inference')
        if any(f.name == CHOOSE_DEFAULT and f.function_class == FUNCTION_ATOMIC for f in functions):
            ctx.kernel_call_module_function_atomic('inference', CHOOSE_DEFAULT, chosen)
    return None


def _additive_units():
    units = set(schema.ADDITIVE_KINDS)
    units.update(name for name, item in state.SETTINGS.derived.items() if item.enabled and item.additive)
    return units
