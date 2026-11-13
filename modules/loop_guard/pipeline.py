# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Конвейеры (П4 канона; ТЗ §6) и страйк-менеджер. Всё здесь синхронное и зовётся из обработчиков событий лент — под
замком ядра, по одному: только быстрые вычисления, лечение — всегда задачей (`cure.py`).

- Поток: порция генерации — новая часть поля ответа (`content` / `thinking`). Дешёвый такт на каждой порции
  (литеральный D1, триггер D3), дорогой (подстрочный D2) — по накоплению `[budget].expensive_every_chars` символов или по
  триггеру. Неточные детекторы (D4 словарь, D5 кружение мысли) — только когда поле набрало
  `[budget].analysis_after_tokens` (решение владельца 12.11), их вердикт — журнал; их подозрение учащает дорогой
  поиск точного повтора. Бюджет: дорогой такт дольше `[budget].max_us_per_chunk` — следующие дорогие такты агента пропускаются до
  накопления нового окна, WARNING `loop_guard.budget_exceeded` — раз на серию.
- Лента: законченное сообщение (своё — по концу потока; чужое — по добавлению; ответ тула — по заполнению слота) — в
  кольца памяти агента, дальше ленточные детекторы (D6, D7).
- Вердикт → решение лестницы (`guardkit.decide`) по инциденту агента; инцидент меняется целиком «сравнить и заменить».
- Окно рецидива: после такта своя генерация и свои сообщения копят окно; прошло без повтора — инцидент закрыт."""
from kernel.acts import names as act_names
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.notifications import SEVERITY_TRACE, SEVERITY_WARNING
from modules.loop_guard import cure, detectors, policy, stages, state
from modules.loop_guard.detectors.base import CHARS_PER_TOKEN, FEED, RING_FEED, RING_OWN, RING_TOOLS, STREAM
from modules.loop_guard.lib import guardkit
from modules.loop_guard.memory import Memory, canonical, fingerprint, normalized

TOKEN_RECEIVING_KEY = 'inference.token_receiving'
FIELD_KEY = 'inference.field'
AUTHOR_OVERRIDE_KEY = 'inference.author_override'
ANSWER_KEY = 'answer'
TOOL_KEY = 'recognizer.tool'
ARGS_KEY = 'recognizer.args'
STREAM_FIELDS = ('content', 'thinking')
COUNT_KEY = 'loop_incidents_count'
#: Микросекунд в секунде — перевод замера бюджета.
US = 1_000_000
#: Во сколько раз чаще идёт поиск точного повтора, когда неточный детектор что-то заподозрил (П1: подозрение учащает
#: проверку). Вчетверо — 128 символов при умолчании 512: поиск по хвосту в 4096 символов ~0,4 мс, на порцию генерации
#: выходит в пределах бюджета.
ALERT_SPEEDUP = 4
#: Запись в книжке детектора: какой уровень подозрения на этом поле уже записан в журнал.
NOTED = 'noted_level'


def _value(meta, key):
    found, value = meta.find_visible(key)
    return value if found else None


def memory_of(agent_id):
    return state.MEMORY.get_or_add(agent_id, lambda: Memory(state.SETTINGS.window.feed_messages))


def receiving(message):
    return _value(message.meta, TOKEN_RECEIVING_KEY) is True


def own(message, agent_id):
    """Своё сообщение агента: автор — он и голос не затенён (ответ тула и реплика «от пользователя» — не его речь)."""
    return message.author == agent_id and not _value(message.meta, AUTHOR_OVERRIDE_KEY)


def _text(message):
    return ''.join(chunk.text for chunk in message.chunks_non_atomic() if hasattr(chunk, 'text'))


# --- поток ---

def portion(ctx, activity, message):
    """Новая порция потока своего ответа агента."""
    chunks = message.chunks_non_atomic()
    if not chunks or not hasattr(chunks[-1], 'text'):
        return
    chunk = chunks[-1]
    field = _value(chunk.meta, FIELD_KEY) or STREAM_FIELDS[0]
    if field not in STREAM_FIELDS:
        return
    agent_id = activity.id
    memory = memory_of(agent_id)
    window = memory.window(message.id, field)
    text = chunk.text
    start = window.seen
    if len(text) < start:
        start = 0                                        # поле пересобрано (новый чанк) — смотреть заново
    if len(text) == start:
        return
    window.seen = len(text)
    added = len(text) - start
    chosen, observe = policy.of(activity)
    _watch(ctx, agent_id, chosen, chars=added)
    settings = state.SETTINGS
    analysed = len(text) >= settings.budget.analysis_after_tokens * CHARS_PER_TOKEN
    every = settings.budget.expensive_every_chars // (ALERT_SPEEDUP if window.alert else 1)
    for name, params in chosen.detectors:
        detector = detectors.REGISTRY[name]
        if detector.scope != STREAM or field not in detector.fields or (not detector.exact and not analysed):
            continue
        notes = window.notes.setdefault(name, {})
        if detector.expensive:
            since = window.since.get(name, 0) + added
            if since < every and not detector.trigger(ctx, text, params):
                window.since[name] = since
                continue
            window.since[name] = 0
            began = _clock(ctx)
            verdict = detector.portion(ctx, text, start, params, message.id, field, settings.window.stream_chars,
                                       notes)
            _budget(ctx, agent_id, began)
        else:
            verdict = detector.portion(ctx, text, start, params, message.id, field, settings.window.stream_chars,
                                       notes)
        if verdict is None:
            continue
        if verdict.level < guardkit.CONFIRMED:
            if verdict.level <= notes.get(NOTED, guardkit.NONE):
                continue                                 # то же подозрение на том же поле — журнал уже знает
            notes[NOTED] = verdict.level
        if not detector.exact:
            window.alert = True                          # подозрение учащает поиск точного повтора (П1)
        judge(ctx, agent_id, verdict, chosen, observe)


def _clock(ctx):
    return ctx.kernel_get_act_atomic(act_names.CLOCK_ACT_NAME).run().value


def _budget(ctx, agent_id, began):
    spent = (_clock(ctx) - began) * US
    if spent <= state.SETTINGS.budget.max_us_per_chunk:
        state.OVERBUDGET.try_remove(agent_id)
        return
    _found, previous = state.OVERBUDGET.update_or_remove(agent_id, lambda found, value: (True, (value or 0) + 1))
    if not previous:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'loop_guard.budget_exceeded',
                                 f'агент {agent_id.value}: поиск повтора занял {spent:.0f} мкс при бюджете '
                                 f'{state.SETTINGS.budget.max_us_per_chunk} — следующий поиск после нового окна')


# --- лента ---

def finished(ctx, activity, message):
    """Сообщение ленты агента готово: своё (поток кончился), чужое, ответ тула (слот заполнен). Учитывается один раз."""
    agent_id = activity.id
    if receiving(message):
        return
    chunks = message.chunks_non_atomic()
    if not chunks:
        return                                           # слот ещё пуст, пустое сообщение — нечего сравнивать
    memory = memory_of(agent_id)
    if not memory.finish(message.id):
        return
    mine = own(message, agent_id)
    text = _text(message)
    memory.last_own_text = text if mine and text else None
    changed = set()                                      # кольца, куда легла новая запись (их детекторы и судят)
    if text:
        memory.feed.append((mine, fingerprint(normalized(text)), message.id))
        changed.add(RING_FEED)
        if mine:
            changed.add(RING_OWN)
    tool = _value(message.meta, TOOL_KEY)
    if _value(message.meta, ANSWER_KEY) is True and isinstance(tool, str):
        args = _value(message.meta, ARGS_KEY)
        memory.tools.append((fingerprint(f'{tool}\n{canonical(args)}\n{normalized(text)}'), message.id))
        changed.add(RING_TOOLS)
    if not changed:
        return
    chosen, observe = policy.of(activity)
    if mine:
        _watch(ctx, agent_id, chosen, messages=1)
    for name, params in chosen.detectors:
        detector = detectors.REGISTRY[name]
        if detector.scope == FEED and detector.ring in changed:
            verdict = detector.message(ctx, memory, params)
            if verdict is not None:
                judge(ctx, agent_id, verdict, chosen, observe)


# --- страйк-менеджер ---

def judge(ctx, agent_id, verdict, chosen, observe):
    """Вердикт → решение лестницы; открытие и рецидив — такт задачей (или запись «было бы» в режиме наблюдения)."""
    number = state.SEQUENCE.increment() + 1
    decisions = []

    def step(found, incident):
        decision = guardkit.decide(incident if found else None, verdict, chosen)
        decisions.append(decision)
        if decision.action == guardkit.OPEN:
            return True, guardkit.Incident(number, verdict.key, branch=chosen.branch_of(verdict.branch)).start_tact(0)
        if decision.action == guardkit.ESCALATE:
            return True, incident.start_tact(decision.tact)
        return found, incident
    _found, previous = state.INCIDENTS.update_or_remove(agent_id, step)
    decision = decisions[-1]
    incident_number = number if decision.action == guardkit.OPEN else (previous.number if previous else 0)
    calibrate(ctx, agent_id, verdict, decision, observe, chosen)
    if decision.action not in (guardkit.OPEN, guardkit.ESCALATE):
        return decision
    if observe:
        state.INCIDENTS.update_or_remove(agent_id, lambda found, value: (found, value.tact_done() if found else value))
        return decision
    if decision.action == guardkit.OPEN:
        activity = ctx.kernel_find_activity_atomic(agent_id)
        if activity is not None:
            activity.meta.add(AREA_SEMILOCAL, COUNT_KEY, 1)
        stages.put(ctx, agent_id, stages.LOOPING, incident_number)
    ctx.kernel_spawn_task_non_atomic(cure.run, ctx, agent_id, verdict, incident_number, decision.tact,
                                     state.EPOCH.get(), name='loop_guard.cure')
    return decision


def _watch(ctx, agent_id, chosen, chars=0, messages=0):
    """Окно рецидива после такта: своя генерация и свои сообщения; прошло без повтора — инцидент закрыт. Первое своё
    законченное сообщение после такта — стадия «вылечен» (окно ещё смотрит: рецидив вернёт болезнь)."""
    seen = []

    def step(found, incident):
        if not found or incident.curing or incident.tact < 0:
            return found, incident
        watched = incident.watched(chars, messages)
        closed = watched.calm(chosen.window('stream_chars'), chosen.window('feed_messages'))
        seen.append((watched, closed))
        return (False, None) if closed else (True, watched)
    state.INCIDENTS.update_or_remove(agent_id, step)
    if not seen:
        return
    watched, closed = seen[-1]
    if closed or (messages and watched.watch_messages == 1):
        stage = stages.current(ctx, agent_id)
        if stage is not None and stage.get('incident') == watched.number and stage.get('state') != stages.HEALED:
            stages.put(ctx, agent_id, stages.HEALED, watched.number)
            ctx.kernel_spawn_task_non_atomic(stages.hold_healed, ctx, agent_id, watched.number,
                                             name='loop_guard.healed')


def calibrate(ctx, agent_id, verdict, decision, observe, chosen):
    """Журнал калибровки (П6): кто, какой детектор, уровень, повторы, решение; тексты — никогда (Redaction §14а).
    Журнал — оповещения ядра TRACE `loop_guard.calibration`: они ложатся в журнал снимков (центральная трасса), своего
    хранилища у модуля нет."""
    if not state.SETTINGS.log.calibration or decision.action == guardkit.IGNORE:
        return                                           # «уже лечится» — журналу не новость
    what = 'было бы ' if observe and decision.action in (guardkit.OPEN, guardkit.ESCALATE) else ''
    ctx.kernel_notify_atomic(SEVERITY_TRACE, 'loop_guard.calibration',
                             f'агент {agent_id.value}: детектор {verdict.detector} ({verdict.source}), уровень '
                             f'{verdict.level_name}, повторов {verdict.repeats}, блок {verdict.period}; решение '
                             f'{what}{decision.action}' + (f', такт {decision.tact + 1}' if decision.tact >= 0 else '')
                             + f'; политика {chosen.name}' + (f'; {verdict.note}' if verdict.note else ''))
