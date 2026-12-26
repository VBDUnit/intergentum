# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ответ на найденные вызовы (ТЗ 2.3 §2.5–§2.11, §2.16) — продолжение синхронного обработчика, под тем же замком.

Сначала каждый вызов разбирается сам по себе: точное имя тула — права (без права — отказ, не подмена на похожий) →
похожесть на доступные тулы → исход на плоскости (картинка с маркером или без) → зона (закрытое рассуждение, цитата,
блок кода с программой — не исполнять без спроса). Потом — цепочки (концепт «Тулы высшего порядка»): тул с
`wraps_next_call` съедает следующий вызов той же зоны как нагрузку, правоассоциативно; цепочка — один вызов и один ответ,
исполняется, только если исполнимо каждое звено; обёртка без нагрузки и цепочка длиннее предела — отказ, соседние
вызовы исполняются. Исполнение: аргументы по схеме, вложения, нагрузка разобранной (`ToolLaunchParams` под `tool`),
копии прав на нагрузку стартовыми сообщениями обёртки (вердикт Р6), создание инструментальной активности и слот под
вызовом той же операцией; иначе — заполненный отказ на месте ответа. n вызовов — n ответов подряд. Потуга (маркер есть,
разобрать нельзя) — отказ с просьбой переписать. В конце — секреты: у каждого звена, чей тул известен (исполнен или
отказан), секретные значения прячутся в ленте до выхода из обработчика (`secret_args`, §2.8); затем сообщение
помечается отсканированным.

Изоляция сбоя (письмо сессии модулей 10.11, трасса `shepherd`; решение владельца 10.11): исключение при разборе или
ответе одного вызова (цепочки) губит только его. Граница — один вызов модели: что делать, известно — на месте вызова
отказ `refused.broken`, соседние исполняются; исключение — ядру дверью доклада (`errors.reported` с виновником, текстом
и стеком; политика ошибок действует как при падении обработчика целиком), молчания нет. Сбой после создания
инструментальной активности, но до места под ответ, — откат активности (тула без ответа не бывает); после места —
вызов запущен, остаётся доклад. Сломанный вызов тула с секретными аргументами прячется эталоном целиком. Ошибка
каскада событий не перехватывается — её детектор ядра отдаёт эмитенту."""
import dataclasses

from kernel.entities.activity import PAYLOAD_ARGUMENT, RoomActivity, ToolActivity, ToolLaunchParams
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.entities.predicates import MessagePredicate
from kernel.events.errors import EventCascadeError, EventVetoedError
from kernel.notifications import SEVERITY_INFO
from kernel.tools import is_secret_placeholder
from kernel.tools.errors import ToolArgumentsError, ToolDisabledError, ToolNotFoundError
from modules.recognizer import state, texts
from modules.recognizer.detector import loose_json
from modules.recognizer.detector.model import (FAIL_TRUNCATED, ZONE_FENCE, ZONE_QUOTE, ZONE_THINKING_CLOSED,
                                               ZONE_THINKING_OPEN)
from modules.recognizer.launch import answers, attachments, check, guid, interrupt, secret_args
from modules.recognizer.launch.common import (AUTO_EXPORT_MARK_KEY, EXPORT_KEY, EXTENDED_KEY, HIDDEN_KEY,
                                             MALFORMED_KEY, SCANNED_KEY, TYPE_KEY, TYPE_TOOL, mark_scanned)
from modules.recognizer.remarks import notes
from modules.recognizer.rights import body as right_body, machine
from modules.recognizer.scoring import outcome as outcomes

#: Зоны, где вызов — цитата или фрагмент программы: исполнить без спроса нельзя (ТЗ §2.5, вердикт Р24). Закрытое
#: размышление — не кандидат вовсе (ТЗ контракта вызова §2.3, решение владельца 03.11): черновик там не исполняется и
#: о нём не спрашивают.
ASK_ZONES = frozenset((ZONE_QUOTE, ZONE_FENCE))
#: Колея без терминатора, найденная по строке `tool: <известное имя>`: картинка исходов `named` — без молчания
#: (ТЗ контракта вызова §2.1). Упоминание `имя(…)` или JSON в прозе остаётся на картинке `unmarked`.
NAMED_TRACK = 'yaml'
CHUNKS_KIND = 'chunks'
ARGS_SEPARATOR = ', '
#: Отказ звена — исход «не исполнять» с готовым текстом на месте ответа (права, неизвестный тул).
REFUSE = 'refuse'
#: Вопрос или замечание с образцом — сообщение в конец ленты, не ответ на вызов (ТЗ §2.14).
NOTE = 'note'
#: Причина отказа звена, на котором распознаватель споткнулся (изоляция сбоя).
BROKEN = 'broken'
#: Причина отказа «значение секретного аргумента — текст системной заглушки» (концепт «Секретные аргументы
#: тулов»; ТЗ `TZ_secret_placeholder_single_source`).
SECRET_STUB = 'secret_stub'
#: Класс ошибки доклада ядру: сбой — внутри синхронного обработчика распознавателя (арх 080 §3).
ERROR_KIND = 'event_handler_error'


class _Turn:
    """Разбор одного сообщения: снимок прав и доступные тулы считаются один раз; якорь — куда ставить следующий ответ."""

    def __init__(self, ctx, activity_id, message):
        self.ctx = ctx
        self.activity_id = activity_id
        self.aliases = state.SETTINGS.detector.allow_aliases
        self.rights = machine.snapshot(ctx, activity_id)
        self.selected = {}
        self._accessible = None
        self.message = message
        self.anchor = message.id
        self.rewritten = False          # автозамена уже убрала исходный текст и секреты
        self.created = None             # активность звена, созданная, но ещё без места под ответ (откат при сбое)
        self.placed = False             # место под ответ звена встало: вызов запущен

    @property
    def accessible(self):
        if self._accessible is None:
            self._accessible = machine.accessible(self.ctx, self.rights, self.aliases)
        return self._accessible

    def put(self, message):
        from modules.recognizer.launch import paths
        paths.tag_answer(self.ctx, self.activity_id, self.message, message)
        self.anchor = self.ctx.kernel_insert_message_after_atomic(self.activity_id, self.anchor, message)
        return self.anchor


@dataclasses.dataclass(frozen=True)
class _Link:
    """Один вызов, разобранный сам по себе: исход, тул (сведения ядра: исполняемый или тот, кому отказано), аргументы
    по схеме, у отказа — текст и причина, запись о секретах."""
    call: object
    kind: str
    tool: object = None
    arguments: tuple = ()
    text: str = ''
    reason: str = ''
    hidden: object = None
    similarity: float = 1.0
    defects: tuple = ()
    chunks: dict = dataclasses.field(default_factory=dict)

    @property
    def wraps(self):
        return self.tool is not None and self.tool.wraps_next_call

    def check_constraints(self, turn, names):
        """До подготовки файлов отсеять аргументы, для которых отсутствуют ограничения."""
        for right in _right_refs(turn, self.tool.name):
            if not names:
                break
            names.difference_update(right_body.constrained_names(turn.ctx, right, names))
        if names:
            text = texts.text('check.no_constraint', tool=self.tool.name, argument=min(names))
            return dataclasses.replace(self, kind=REFUSE, text=text, reason=check.NO_CONSTRAINT)
        return self


def respond(ctx, activity_id, message, report, *, secret_values=(), selected=()):
    from modules.recognizer.launch.pipeline import known
    turn = _Turn(ctx, activity_id, message)
    items = sorted([(call.segment, call.span[0], call) for call in report.calls] +
                   [(attempt.segment, attempt.span[0], attempt) for attempt in report.attempts],
                   key=lambda item: (item[0], item[1]))
    items = [item[2] for item in items]
    calls = [item for item in items if _is_call(item)]
    turn.secret_values = {id(item): dict(values) for item, values in zip(calls, secret_values)}
    turn.selected = {id(call): parts for call, (tool, parts) in zip(calls, selected) if call.name == tool}
    links = {id(item): _resolve(turn, item, known) for item in items if _is_call(item)}
    from modules.recognizer.launch import paths
    hidden = [link.hidden for link in links.values() if link.hidden is not None
              and not turn.secret_values.get(id(link.call))]
    remarks = {}                                         # замечания и вопросы — в конец ленты, после всех ответов
    try:
        if paths.expand(turn, items, links):
            return
        _answer_all(turn, items, links, remarks)
    finally:
        if not turn.rewritten:
            _hide(turn, hidden, remarks)
        mark_scanned(message)
    if remarks:
        notes.put(ctx, activity_id, '\n\n'.join(remarks.values()))


def _answer_all(turn, items, links, remarks):
    ctx, activity_id, message = turn.ctx, turn.activity_id, turn.message
    index = 0
    position = 0
    while position < len(items):
        item = items[position]
        position += 1
        if not _is_call(item):
            _note(remarks, ('attempt', item.reason), _attempt_text(item))   # потуга с маркером: всегда, мимо накопителя
            message.meta.set(AREA_SEMILOCAL, MALFORMED_KEY, True)
            continue
        chain = [links[id(item)]]
        if chain[0].kind == outcomes.SILENCE or item.zone == ZONE_THINKING_CLOSED:
            continue                                     # не вызов — ответа нет, сообщение просто отсканировано
        while chain[-1].wraps and position < len(items) and _is_call(items[position]) \
                and items[position].zone == item.zone and links[id(items[position])].kind != outcomes.SILENCE:
            chain.append(links[id(items[position])])     # обёртка съедает следующий вызов той же зоны
            position += 1
        if chain[0].kind == NOTE:
            _note(remarks, (chain[0].reason, chain[0].tool.name, chain[0].arguments), chain[0].text)  # не ответ на вызов
            continue
        if _answer_guarded(turn, chain, index):
            notes.streak(ctx, activity_id, False)
            remark = _after_execution(turn, chain[0])
            if remark is not None:
                _note(remarks, ('executed', chain[0].tool.name, chain[0].arguments), remark)
        index += 1


def _hide(turn, hidden, remarks):
    """Секреты всех вызовов сообщения — до выхода из обработчика, и при сбое ответов тоже. Сбой самого скрытия — доклад
    и повтор эталоном целиком у каждого вызова с секретами: секрет не остаётся в ленте ни при какой ошибке разбора."""
    ctx = turn.ctx
    try:
        replaced = secret_args.hide(ctx, turn.activity_id, turn.message, hidden)
    except EventCascadeError:
        raise
    except Exception as error:                           # граница изоляции (решение владельца 10.11)
        _report(turn, error, 'скрытие секретов')
        replaced = secret_args.hide(ctx, turn.activity_id, turn.message,
                                    [secret_args.Hidden(record.call, record.tool, (), (), whole=True)
                                     for record in hidden])
    for record in replaced:
        _note(remarks, ('replaced', record.tool, record.arguments),
              notes.remark(ctx, record.call, 0.0, head=texts.text('remark.replaced', tool=record.call.name)))


def _report(turn, error, where):
    """Сбой, пойманный на границе вызова, — ядру дверью доклада (виновник — распознаватель)."""
    turn.ctx.kernel_report_error_atomic(error, ERROR_KIND,
                                        where=f'распознаватель, {where}; активность {turn.activity_id.value}')


def _note(remarks, key, text):
    """Замечание или вопрос к сообщению (трасса fir 2.3): на сообщение — одно сообщение-замечание, одинаковый вызов,
    повторённый моделью несколько раз, — один раз. Ключ — что сломано и у какого вызова, не текст: тексты
    вариативные, у повторов они разные."""
    remarks.setdefault(repr(key), text)


def _is_call(item):
    return hasattr(item, 'name')


def _resolve(turn, call, known):
    """Исход одного вызова и его тул; запись о секретах — у каждого вызова, чей тул известен. Решение — в трассу
    (INFO `recognizer.call_decided`, ТЗ контракта вызова §2.6). Сбой разбора — отказ звена `broken` с докладом ядру."""
    exact = None
    try:
        exact = known(turn.ctx, call.name)
        link = _decide(turn, call, exact)
        if link.kind == outcomes.EXECUTE:
            link = _prepare_chunks(turn, link)
        if call.zone != ZONE_THINKING_CLOSED:
            _trace(turn, call, link)
        return link
    except EventCascadeError:
        raise
    except Exception as error:                           # граница изоляции — один вызов (решение владельца 10.11)
        _report(turn, error, f'разбор вызова «{call.name}»')
        found = turn.ctx.kernel_find_tool_atomic(exact, False) if exact is not None else None
        tool = found[0] if found is not None else None
        return _Link(call, REFUSE, tool, (), texts.text('refused.broken', tool=call.name), BROKEN,
                     secret_args.whole_call(call, tool))


def _prepare_chunks(turn, link):
    kinds = {arg.name for arg in link.tool.arguments if arg.kind == CHUNKS_KIND}
    if not any(name in kinds for name, _ in link.arguments):
        return link

    def refuse(key, reason, **values):
        return dataclasses.replace(link, kind=REFUSE, reason=reason,
                                   text=texts.text(key, tool=link.tool.name, **values))

    checked = link.check_constraints(turn, {name for name, value in link.arguments
                                            if name not in kinds or not attachments.empty(value)})
    if checked.kind == REFUSE:
        return checked

    prepared = {}
    for name, value in link.arguments:
        if name not in kinds:
            continue
        try:
            parts = attachments.prepare(turn.ctx, turn.activity_id, value,
                                        selected=turn.selected.get(id(link.call), {}).get(name))
        except attachments.AttachmentRefused as error:
            key, reason = _ATTACHMENT_REFUSALS[type(error)]
            hidden = link.hidden and name in link.hidden.secrets
            argument = name if error.position is None else f'{name}[{error.position}]'
            if isinstance(error, attachments.MissingAttachmentId) and not hidden:
                references = turn.ctx.kernel_suggest_attachments_atomic(turn.activity_id, error.name)
                if references:
                    return refuse('refused.attachment_choices', reason, argument=argument,
                                  choices='\n'.join(references))
            return refuse(key, reason, argument=argument, name=name if hidden else error.name[:120])
        path = next((part.source for part in parts if part.chunk is None), None)
        if path is not None:
            if link.hidden and name in link.hidden.secrets:
                return refuse('refused.secret_path', 'attachment_file', argument=name)
            if not state.SETTINGS.attachments.allow_paths_instead_of_chunks:
                from modules.recognizer.launch import path_hint
                key, values = path_hint.for_disabled(turn, path)
                return refuse(key, 'attachment_file', argument=name, **values)
            from modules.recognizer.launch.paths import READ_TOOL
            found = turn.ctx.kernel_find_tool_atomic(READ_TOOL, False)
            if found is None or not machine.decide(turn.ctx, found[0], turn.rights, turn.aliases).allowed:
                return refuse('refused.read_unavailable', 'attachment_file', argument=name, path=path)
        prepared[name] = parts
    return dataclasses.replace(link, chunks=prepared)


def _decide(turn, call, exact):
    ctx = turn.ctx
    if exact is not None:
        tool = ctx.kernel_find_tool_atomic(exact, False)[0]
        verdict = machine.decide(ctx, tool, turn.rights, turn.aliases)
        if not verdict.allowed:
            # Секреты отказанного вызова — по аргументам, разложенным по схеме тула (переименованный ключ, склейка
            # формата пар), а не по ключам, как их написала модель: секрет не переживает обработчик и при отказе.
            arranged = state.SCORER.score(call, (tool,))[0].arguments
            return _Link(call, REFUSE, tool, arranged, texts.text(f'refused.{verdict.reason}', tool=call.name),
                         verdict.reason, secret_args.collect(call, tool, arranged))
        pool = (tool,) + tuple(item for item in turn.accessible if item.name != tool.name)
    else:
        pool = turn.accessible
    matches = state.SCORER.score(call, pool)
    decision = outcomes.decide(matches, _plane(call), state.SETTINGS.detector.ask_band)
    kind = decision.kind
    if kind == outcomes.SILENCE:
        return _Link(call, kind)
    best = decision.best
    tool = ctx.kernel_find_tool_atomic(best.tool, False)[0] if best is not None else None
    arguments = best.arguments if best is not None else ()
    overrides = getattr(turn, 'secret_values', {}).get(id(call), {})
    arguments = tuple((name, overrides.get(name, value)) for name, value in arguments)
    hidden = secret_args.collect(call, tool, arguments)
    defects = tuple(call.defects) + tuple(best.defects) if best is not None else tuple(call.defects)
    # Значение секретного аргумента — текст системной заглушки: модель вернула в секрет строку, которую система
    # поставила в её же ленту (концепт «Секретные аргументы тулов»; ТЗ `TZ_secret_placeholder_single_source`).
    # Отказ до запуска и **выше** ветки `unaccounted`: полезная причина должна быть первой и не должна копиться в
    # серию ошибок записи — вызов записан правильно, сломано только значение.
    stub = _stub_argument(hidden)
    if stub is not None:
        return _Link(call, REFUSE, tool, arguments,
                     texts.text('refused.secret_stub', tool=call.name, argument=stub), SECRET_STUB, hidden,
                     decision.similarity, defects)
    stub = attachments.placeholder_argument(tool, arguments)
    if stub is not None:
        return _Link(call, REFUSE, tool, arguments,
                     texts.text('refused.attachment_stub', tool=call.name, argument=stub), 'attachment_stub', hidden,
                     decision.similarity, defects)
    if kind == outcomes.EXECUTE and call.zone in ASK_ZONES:
        kind = outcomes.ASK
    if kind == outcomes.ASK and len(decision.band) <= 1 and call.zone not in ASK_ZONES:
        kind = outcomes.REMARK                           # вопрос — только ничья тулов; иначе — факт (ТЗ контракта §2.2)
    if best is None:
        return _Link(call, REFUSE, None, (), texts.text('refused.unknown', tool=call.name), 'unknown')
    if call.unaccounted and call.zone not in ASK_ZONES:
        text = _unaccounted_text(call, arguments)
        if _failed(turn, call):
            text = text + '\n\n' + notes.sample(ctx, tool, arguments)
        return _Link(call, REFUSE, tool, arguments, text, 'unaccounted', hidden, decision.similarity, defects)
    if kind == outcomes.EXECUTE:
        return _Link(call, kind, tool, arguments, hidden=hidden, similarity=decision.similarity, defects=defects)
    if kind == outcomes.ASK:
        return _Link(call, NOTE, tool, arguments, _question(ctx, call, decision.band), 'ask', hidden,
                     decision.similarity, defects)
    text = notes.not_run(ctx, call, decision.similarity, tool, best.defects)
    if _failed(turn, call):
        text = text + '\n\n' + notes.sample(ctx, tool, arguments)
    return _Link(call, NOTE, tool, arguments, text, 'remark', hidden, decision.similarity, defects)


def _failed(turn, call):
    """Ошибка записи вызова — в серию агента (образец после `[remarks].sample_after` подряд); черновик в закрытом
    размышлении не вызов — серию не трогает."""
    return call.zone != ZONE_THINKING_CLOSED and notes.streak(turn.ctx, turn.activity_id, True)


def _stub_argument(hidden):
    """Имя секретного аргумента, значение которого — текст системной заглушки (предикат реестра служебных текстов
    ядра), или `None`. Проверяются только секретные аргументы того тула, которому вызов, — их отобрал
    `secret_args.collect`: заглушка в обычном аргументе — беда команды, а не секретная механика, такой тул
    исполняется (ТЗ `TZ_secret_placeholder_single_source` §4)."""
    if hidden is None:
        return None
    return next((name for name, value in hidden.arguments
                 if name in hidden.secrets and is_secret_placeholder(_as_text(value))), None)


def _plane(call):
    """Картинка исходов: с маркером — `marked`; найден по строке `tool: <имя>` — `named`; иначе — `unmarked`."""
    if call.reliability is not None:
        return state.PLANES[0]
    return state.PLANES[2] if call.track == NAMED_TRACK else state.PLANES[1]


#: Сколько знаков неучтённого текста показать модели: начало — чтобы узнала своё; длина — полностью числом.
UNACCOUNTED_HEAD = 60


def _unaccounted_text(call, arguments):
    """Отказ за текст после вызова колеи без терминатора: сколько знаков вне аргументов, с чего начинаются, что
    вошло в аргументы (имена и длины) — факт, а правило формата — одной фразой."""
    head = ' '.join(call.unaccounted[:UNACCOUNTED_HEAD].split())
    if len(call.unaccounted) > UNACCOUNTED_HEAD:
        head += '…'
    parsed = ', '.join(f'{name} — {len(value) if isinstance(value, str) else len(_as_text(value))}'
                       for name, value in arguments) or '—'
    return texts.text('refused.unaccounted', tool=call.name, chars=len(call.unaccounted), head=head, parsed=parsed)


def _trace(turn, call, link):
    """INFO `recognizer.call_decided`: тул, исход, похожесть, виды дефектов, длины аргументов и неучтённого текста —
    без значений (секреты; содержимое лент в оповещения не попадает)."""
    outcome = link.reason or link.kind
    lengths = {name: len(value) if isinstance(value, str) else len(_as_text(value)) for name, value in link.arguments}
    turn.ctx.kernel_notify_atomic(SEVERITY_INFO, 'recognizer.call_decided', {
        'tool': link.tool.name if link.tool is not None else call.name, 'written': call.name, 'outcome': outcome,
        'similarity': round(link.similarity, 3), 'defects': sorted({defect.kind for defect in link.defects}),
        'track': call.track, 'zone': call.zone, 'arguments': lengths, 'unaccounted': len(call.unaccounted),
        'activity': turn.activity_id.value})


def _question(ctx, call, band):
    """Вопрос «ты хотел X?» со списком тулов полосы — без восстановленного вызова (решение владельца 02.11)."""
    return texts.text('question', options=' / '.join(match.tool for match in band) or call.name)


def _attempt_text(attempt):
    if attempt.reason == FAIL_TRUNCATED:
        return texts.text('attempt.truncated')
    return texts.text('attempt', reason=attempt.reason)


def _after_execution(turn, head):
    """Замечание после исполнения: вызов в незакрытом рассуждении — всегда (вердикт Р20); иначе — по накопителю."""
    call = head.call
    if call.zone == ZONE_THINKING_OPEN:
        return notes.remark(turn.ctx, call, head.similarity, head=texts.text('remark.thinking', tool=call.name))
    if notes.owe(turn.ctx, turn.activity_id, head.similarity):
        return notes.remark(turn.ctx, call, head.similarity)
    return None


def _answer_guarded(turn, chain, index):
    """`_answer` за границей изоляции: сбой до создания активности — отказ `broken` на месте ответа; после создания, но
    до места под ответ, — откат активности и тот же отказ; после места — вызов запущен, остаётся доклад."""
    turn.created, turn.placed = None, False
    try:
        return _answer(turn, chain, index)
    except EventCascadeError:
        raise
    except Exception as error:                           # граница изоляции — одна цепочка (решение владельца 10.11)
        call = chain[0].call
        _report(turn, error, f'ответ на вызов «{call.name}»')
        if turn.placed:
            return True
        if turn.created is not None:
            turn.ctx.kernel_delete_activity_atomic(turn.created)
        _refuse(turn, call.name, index, call.call_id, texts.text('refused.broken', tool=call.name), BROKEN)
        return False
    finally:
        turn.created, turn.placed = None, False


def _answer(turn, chain, index):
    """Ответ на один вызов или цепочку: первое неисполнимое звено отказывает за всю цепочку; `True` — исполнено."""
    head = chain[0]
    call = head.call
    limit = state.SETTINGS.detector.max_chain_depth
    if len(chain) > limit:
        _refuse(turn, call.name, index, call.call_id, texts.text('refused.chain_depth', count=len(chain), limit=limit),
                'chain_depth')
        return False
    failed = next((link for link in chain if link.kind != outcomes.EXECUTE), None)
    if failed is not None:
        _refuse(turn, call.name, index, call.call_id, failed.text, failed.reason)
        return False
    if chain[-1].wraps:
        _refuse(turn, call.name, index, call.call_id, texts.text('refused.no_payload', tool=chain[-1].call.name),
                'no_payload')
        return False
    try:
        rights = {link.tool.name: _right_refs(turn, link.tool.name) for link in chain}
        params = _params(turn, chain, rights)
    except attachments.AttachmentRefused as missing:
        key, reason = _ATTACHMENT_REFUSALS[type(missing)]
        _refuse(turn, call.name, index, call.call_id, texts.text(key, tool=call.name, name=missing.name), reason)
        return False
    links = check.links_of(turn.ctx, params, rights.__getitem__)
    fingerprint = guid.fingerprint(turn.ctx, links, chain)
    args_text = _args_text(chain, params)[:state.SETTINGS.answer.answer_meta_args_limit]
    if guid.asks(turn, params.tool_name, index, call.call_id, args_text, fingerprint):
        return False                                     # повтор того же вызова — переспрос с кодом вместо запуска
    launch_params = dataclasses.replace(params, launch_check=check.make(turn.ctx, links))
    return _execute(turn, call, index, launch_params, links, args_text, fingerprint)


#: Отказ по вложению: вид → (ключ текста банка, причина для оповещения).
_ATTACHMENT_REFUSALS = {
    attachments.MissingAttachmentId: ('refused.attachment_id_missing', 'attachment_id_missing'),
    attachments.AmbiguousAttachmentId: ('refused.attachment_id_collision', 'attachment_id_collision'),
    attachments.AmbiguousAttachment: ('refused.ambiguous_chunks', 'ambiguous_chunks'),
    attachments.AttachmentNotFound: ('refused.attachment', 'attachment'),
    attachments.AttachmentIsFile: ('refused.attachment_file', 'attachment_file'),
    attachments.AttachmentBadList: ('refused.attachment_list', 'attachment_list'),
    attachments.AttachmentListNeedsBoundaries: ('refused.attachment_boundaries', 'attachment_list'),
}


def _params(turn, chain, rights):
    """Параметры запуска звена: аргументы по схеме, нагрузка — следующее звено разобранным под `tool`, стартовые
    сообщения — копии прав на все звенья ниже (вложенный вызов найдёт право в ленте обёртки; у корня комнаты права
    вызвавшего за горизонт не проникают — их дают копии)."""
    link = chain[0]
    arguments = check.effective_arguments(turn.ctx, link.tool, tuple(_arguments(link)), rights[link.tool.name])
    if len(chain) > 1:
        arguments += ((PAYLOAD_ARGUMENT, _params(turn, chain[1:], rights)),)
    return ToolLaunchParams(link.tool.name, arguments, start_messages=_rights_copies(turn, chain[1:]))


def _arguments(link):
    for name, value in link.arguments:
        if name in link.chunks:
            parts = link.chunks[name]
            for part in parts:
                if part.chunk is None:
                    raise attachments.AttachmentIsFile(part.source)
            yield name, tuple(part.chunk for part in parts)
        else:
            yield name, _as_text(value)


def _rights_copies(turn, links):
    """Копии сообщений-прав снимка на тулы звеньев (вердикт Р6): текст тот же, `type=tool`, слабое — слабым; помечены
    отсканированными — копия права не вызов. Запреты не копируются: звено с запретом не исполняется вовсе."""
    seen = set()
    out = []
    for link in links:
        for right in machine.decide(turn.ctx, link.tool, turn.rights, turn.aliases).rights:
            if right.deny or right.message.id in seen:
                continue
            seen.add(right.message.id)
            copy = Message(right.message.chunks, author=right.message.author or turn.activity_id)
            copy.meta.set(AREA_GLOBAL, TYPE_KEY, TYPE_TOOL)
            if right.extended:
                copy.meta.set(AREA_GLOBAL, EXTENDED_KEY, True)
            copy.meta.set(AREA_SEMILOCAL, SCANNED_KEY, True)
            out.append(copy)
    out.reverse()                                        # снимок — от новых к старым; в ленте — по порядку
    return tuple(out)


def _right_refs(turn, tool_name):
    """Права снимка на тул звена — ссылками для функции-проверки и её документа (запреты сюда не доходят: звено с
    запретом не исполняется)."""
    tool = turn.ctx.kernel_find_tool_atomic(tool_name, False)[0]
    return check.refs_of(machine.decide(turn.ctx, tool, turn.rights, turn.aliases).rights)


def _write_document(ctx, created, links):
    """Документ ссылок на права — там, где живёт функция-проверка, до старта тела (обработчик ещё держит замок).

    - Инструментальная активность и комната с корнем-тулом: чанком в первое сообщение активности (у комнаты — её
      корневой: туда ядро переносит проверку, её же восстанавливают).
    - Комната с корнем-агентом: проверка живёт на самой комнате (ядро откладывает настройку корня до её успеха), лента
      корня при вызове пуста (общая с комнатой) — документ отдельным сообщением от имени комнаты, скрытым от модели
      (`inference.hidden`): восстановление находит его по id комнаты (трасса fir 2.2)."""
    activity = ctx.kernel_find_activity_atomic(created)
    if isinstance(activity, RoomActivity) and not isinstance(ctx.kernel_find_activity_atomic(activity.root_id),
                                                              ToolActivity):
        message = Message((TextChunk(check.document(links)),), author=created)
        message.meta.set(AREA_GLOBAL, HIDDEN_KEY, True)
        ctx.kernel_add_message_atomic(created, message)
        return
    target = activity.root_id if isinstance(activity, RoomActivity) else created
    found = ctx.kernel_find_message_ascending_atomic(target, MessagePredicate(author=target), check.OWN_FEED_FROM_START)
    ctx.kernel_append_chunk_atomic(target, found[1].id, TextChunk(check.document(links)))


def _execute(turn, call, index, params, links, args_text, fingerprint):
    ctx = turn.ctx
    try:
        created = ctx.kernel_create_tool_activity_atomic(turn.activity_id, params)
    except ToolArgumentsError as error:
        _refuse(turn, call.name, index, call.call_id, texts.text('refused.arguments', tool=call.name, detail=str(error)),
                'arguments')
        return False
    except (ToolDisabledError, ToolNotFoundError, EventVetoedError) as error:
        _refuse(turn, call.name, index, call.call_id, texts.text('refused.unavailable', tool=call.name,
                                                                 detail=str(error)), 'unavailable')
        return False
    turn.created = created
    _write_document(ctx, created, links)
    slot = answers.slot(created, params.tool_name, index, call.call_id, args_text, fingerprint)
    try:
        turn.put(slot)
    except EventVetoedError as error:
        turn.created = None
        ctx.kernel_delete_activity_atomic(created)       # ответ не встал — запуска нет: откат
        _refuse(turn, call.name, index, call.call_id, texts.text('refused.unavailable', tool=call.name,
                                                                 detail=str(error)), 'unavailable')
        return False
    turn.created, turn.placed = None, True
    if interrupt.wants(ctx, params.tool_name):
        interrupt.watch(turn.activity_id, slot.id, created)
    _mark_export(turn, params.tool_name)
    return True


def _mark_export(turn, tool_name):
    """Запущенный вызов — сообщению вызова `export` = метки `auto_export_mark` тула (концепт 044, реестр 120): только
    при запуске (отказанный наружу ничего не отдал); с уже стоящими и метками соседних вызовов — без повторов, по порядку
    появления."""
    found = turn.ctx.kernel_find_tool_atomic(tool_name, False)
    marks = _marks(dict(found[0].meta).get(AUTO_EXPORT_MARK_KEY)) if found is not None else ()
    if not marks:
        return
    meta = turn.message.meta
    current = _marks(meta.try_get(AREA_GLOBAL, EXPORT_KEY)[1])
    merged = current + tuple(mark for mark in dict.fromkeys(marks) if mark not in current)
    if merged != current:
        meta.set(AREA_GLOBAL, EXPORT_KEY, list(merged))


def _marks(value):
    """Значение метки потока → кортеж меток: строка — одна, список или кортеж — по порядку, иное — ничего."""
    if isinstance(value, str):
        return (value,) if value else ()
    if isinstance(value, (list, tuple)):
        return tuple(item for item in value if isinstance(item, str) and item)
    return ()


def _refuse(turn, tool, index, call_id, text, reason):
    turn.put(answers.refusal(turn.activity_id, tool, index, call_id, text))
    turn.ctx.kernel_notify_atomic(SEVERITY_INFO, 'recognizer.call_refused',
                                  f'тул «{tool}» не запущен: {reason}; активность {turn.activity_id.value}')


def _as_text(value):
    """Значение аргумента в текст: строка — как есть, структура и число — той же записью (вердикт Р25)."""
    return value if isinstance(value, str) else loose_json.dump(value)


def _args_text(chain, params):
    """Аргументы для меты ответа (`recognizer.args`): имена и значения, секреты — заглушкой; вложения — видимыми
    именами; нагрузка — `tool=имя(аргументы)`."""
    parts = []
    for name, value in secret_args.masked_pairs(chain[0].hidden, params.arguments):
        if name == PAYLOAD_ARGUMENT and isinstance(value, ToolLaunchParams):
            shown = f'{value.tool_name}({_args_text(chain[1:], value)})'
        elif isinstance(value, str):
            shown = value
        else:
            shown = '\n'.join(chunk.attachment_reference for chunk in value)
        parts.append(f'{name}={shown}')
    return ARGS_SEPARATOR.join(parts)
