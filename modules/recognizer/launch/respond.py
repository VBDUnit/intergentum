# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ответ на найденные вызовы (ТЗ 2.3 §2.6–§2.11) — продолжение синхронного обработчика, под тем же замком.

Для каждого вызова по порядку: точное имя тула — права (без права — отказ, не подмена на похожий) → похожесть на
доступные тулы → исход на плоскости (картинка с маркером или без) → зона (закрытое рассуждение, цитата, блок кода с
программой — не исполнять без спроса) → исполнение: аргументы по схеме, вложения, создание инструментальной активности
и слот под вызовом той же операцией; иначе — заполненный отказ на месте ответа. n вызовов — n ответов подряд. Потуга
(маркер есть, разобрать нельзя) — отказ с просьбой переписать. В конце — секреты: у каждого вызова, чей тул известен
(исполнен или отказан), секретные значения прячутся в ленте до выхода из обработчика (`secret_args`, §2.8); затем сообщение
помечается отсканированным."""
from kernel.entities.activity import ToolLaunchParams
from kernel.events.errors import EventVetoedError
from kernel.notifications import SEVERITY_INFO
from kernel.tools.errors import ToolArgumentsError, ToolDisabledError, ToolNotFoundError
from modules.recognizer import state, texts
from modules.recognizer.detector import loose_json
from modules.recognizer.detector.model import ZONE_FENCE, ZONE_QUOTE, ZONE_THINKING_CLOSED
from modules.recognizer.launch import answers, attachments, secret_args
from modules.recognizer.launch.common import mark_scanned
from modules.recognizer.rights import machine
from modules.recognizer.scoring import outcome as outcomes

#: Зоны, где вызов — пересказ или фрагмент программы: исполнить без спроса нельзя (ТЗ §2.5, вердикты Р20, Р24).
ASK_ZONES = frozenset((ZONE_THINKING_CLOSED, ZONE_QUOTE, ZONE_FENCE))
CHUNKS_KIND = 'chunks'
ARGS_SEPARATOR = ', '


class _Turn:
    """Разбор одного сообщения: снимок прав и доступные тулы считаются один раз; якорь — куда ставить следующий ответ."""

    def __init__(self, ctx, activity_id, message):
        self.ctx = ctx
        self.activity_id = activity_id
        self.aliases = state.SETTINGS.detector.allow_aliases
        self.rights = machine.snapshot(ctx, activity_id)
        self._accessible = None
        self.anchor = message.id

    @property
    def accessible(self):
        if self._accessible is None:
            self._accessible = machine.accessible(self.ctx, self.rights, self.aliases)
        return self._accessible

    def put(self, message):
        self.anchor = self.ctx.kernel_insert_message_after_atomic(self.activity_id, self.anchor, message)
        return self.anchor


def respond(ctx, activity_id, message, report):
    from modules.recognizer.launch.pipeline import known
    turn = _Turn(ctx, activity_id, message)
    items = sorted([(call.segment, call.span[0], 'call', call) for call in report.calls] +
                   [(attempt.segment, attempt.span[0], 'attempt', attempt) for attempt in report.attempts],
                   key=lambda item: (item[0], item[1]))
    hidden = []
    for index, (_segment, _start, kind, item) in enumerate(items):
        if kind == 'call':
            record = _call(turn, item, index, known(ctx, item.name))
            if record is not None:
                hidden.append(record)
        else:
            _refuse(turn, '?', index, None, texts.text('attempt', reason=item.reason), 'attempt')
    secret_args.hide(ctx, activity_id, message, hidden)
    mark_scanned(message)


def _call(turn, call, index, exact):
    """Ответ на один вызов; вернуть запись о его секретах (`secret_args.collect`) или `None`."""
    ctx = turn.ctx
    if exact is not None:
        tool = ctx.kernel_find_tool_atomic(exact, False)[0]
        verdict = machine.decide(ctx, tool, turn.rights, turn.aliases)
        if not verdict.allowed:
            _refuse(turn, call.name, index, call.call_id, texts.text(f'refused.{verdict.reason}', tool=call.name),
                    verdict.reason)
            return secret_args.collect(call, tool, call.arguments)
        pool = (tool,) + tuple(item for item in turn.accessible if item.name != tool.name)
    else:
        pool = turn.accessible
    matches = state.SCORER.score(call, pool)
    plane = state.PLANES[0] if call.reliability is not None else state.PLANES[1]
    decision = outcomes.decide(matches, plane, state.SETTINGS.detector.ask_band)
    kind = decision.kind
    if kind == outcomes.SILENCE:
        return None                                      # не вызов — ответа нет, сообщение просто отсканировано
    best = decision.best
    hidden = secret_args.collect(call, ctx.kernel_find_tool_atomic(best.tool, False)[0], best.arguments) if best else None
    if kind == outcomes.EXECUTE and call.zone in ASK_ZONES:
        kind = outcomes.ASK
    if kind == outcomes.EXECUTE:
        _execute(turn, call, index, decision.best, hidden)
    elif kind == outcomes.ASK:
        options = ' / '.join(match.tool for match in decision.band) or call.name
        _refuse(turn, call.name, index, call.call_id, texts.text('question', options=options), 'ask')
    elif kind == outcomes.REMARK:
        key = 'refused.unknown' if exact is None and not matches else 'remark'
        sample = decision.best.tool if decision.best is not None else call.name
        _refuse(turn, call.name, index, call.call_id, texts.text(key, tool=call.name, sample=sample), 'remark')
    return hidden


def _execute(turn, call, index, best, hidden):
    ctx = turn.ctx
    tool = ctx.kernel_find_tool_atomic(best.tool, False)[0]
    kinds = {argument.name: argument.kind for argument in tool.arguments}
    arguments = []
    for name, value in best.arguments:
        if kinds.get(name) == CHUNKS_KIND:
            try:
                arguments.append((name, attachments.resolve(ctx, turn.activity_id, _as_text(value))))
            except attachments.AttachmentNotFound as missing:
                _refuse(turn, call.name, index, call.call_id,
                        texts.text('refused.attachment', tool=call.name, name=missing.name), 'attachment')
                return
        else:
            arguments.append((name, _as_text(value)))
    try:
        created = ctx.kernel_create_tool_activity_atomic(turn.activity_id, ToolLaunchParams(tool.name, tuple(arguments)))
    except ToolArgumentsError as error:
        _refuse(turn, call.name, index, call.call_id, texts.text('refused.arguments', tool=call.name, detail=str(error)),
                'arguments')
        return
    except (ToolDisabledError, ToolNotFoundError, EventVetoedError) as error:
        _refuse(turn, call.name, index, call.call_id, texts.text('refused.unavailable', tool=call.name,
                                                                 detail=str(error)), 'unavailable')
        return
    slot = answers.slot(created, tool.name, index, call.call_id, _args_text(secret_args.masked_pairs(hidden, arguments)))
    try:
        turn.put(slot)
    except EventVetoedError as error:
        ctx.kernel_delete_activity_atomic(created)       # ответ не встал — запуска нет: откат
        _refuse(turn, call.name, index, call.call_id, texts.text('refused.unavailable', tool=call.name,
                                                                 detail=str(error)), 'unavailable')


def _refuse(turn, tool, index, call_id, text, reason):
    turn.put(answers.refusal(turn.activity_id, tool, index, call_id, text))
    turn.ctx.kernel_notify_atomic(SEVERITY_INFO, 'recognizer.call_refused',
                                  f'тул «{tool}» не запущен: {reason}; активность {turn.activity_id.value}')


def _as_text(value):
    """Значение аргумента в текст: строка — как есть, структура и число — той же записью (вердикт Р25)."""
    return value if isinstance(value, str) else loose_json.dump(value)


def _args_text(arguments):
    """Аргументы для меты ответа (`recognizer.args`): имена и значения; вложения — видимыми именами."""
    parts = []
    for name, value in arguments:
        shown = value if isinstance(value, str) else '\n'.join(chunk.visible_name for chunk in value)
        parts.append(f'{name}={shown}')
    return ARGS_SEPARATOR.join(parts)
