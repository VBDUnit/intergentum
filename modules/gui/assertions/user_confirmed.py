# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждение `user_confirmed` — «этот вызов разрешил человек» (арх gui §11, v26.187; решения владельца 09.11).

Асинхронный лист ограничения аргумента: синхронного ответа нет никогда (`can_run_sync` — «нет»). Проверку гоняет
распознаватель в функции-проверке перед запуском тула — в задаче проверяемой инструментальной активности, до её тела.
Таймаут проверяемого тула в это время не идёт (ядро, канон v26.188).

Вопрос — обычный тул `ask_user`, дочерний у проверяемого (нода справа от него): «Разрешить вызов тула …?» с
аргументами вызова (секреты — заглушкой ядра) и кнопками «Разрешить» / «Запретить». Отвечает только окно
(`ask_user` принимает ответ от активности интерфейса). Итог `ask_user` — ответ человека текстом — утверждение разбирает
по наборам слов «да» / «нет» (`answers.py`): да → истина; нет → «человек не разрешил этот вызов»; не понят → отказ
с текстом ответа; `ask_user` не дождался → «человек не ответил»; окна в зоне нет → «спросить некого». Причина —
словами, что решил человек: агенту ясно, что перебор аргументов не поможет. Галок «всегда» нет — каждый вызов
спрашивается отдельно.

`ask_user` рождает задача модуля gui (кадр «задача» с идентичностью gui): тело утверждения идёт в кадре вызвавшего
проверку модуля, и рождённое оттуда числилось бы за ним. Перед рождением — штатное ожидание снятия паузы мира.

Один вопрос на вызов: ожидание (`Pending`) — по id проверяемой активности (`state.CONFIRMS`), исход живёт, пока
она жива; второй асинхронный узел той же проверки получает тот же ответ, вопрос не повторяется.

Перезагрузка мира (решение владельца 09.11 — «ждать дальше»): после вливания ожидания очищаются, проверяемый тул
перепроверяет права, находит своего живого дочернего `ask_user` (тело его встало заново и вопрос второй раз не
задаёт) и ждёт его. Исход `ask_user` публикует по id своего эмиттера в любом порядке относительно проверки: кто
пришёл первым, тот и заводит ожидание.

Снос проверяемого тула: ожидание проверки отменяется ядром; `ask_user` сам видит, что спрашивавшего нет, и уходит
(«вопрос снят»). Снос самого вопроса (ноды `ask_user`) без ответа — отказ «вопрос снят»."""
# CANON-QUESTION: арх gui §7 (v26.128) пишет «тула ask_user нет», §11 — вопрос уведомлением по потоку и имя
# `user_confirmed`. Сделано по решениям владельца 09.11: вопрос — дочерний ask_user, ответ — только из окна, имя —
# `gui.user_confirmed` (гейт ядра требует «неймспейс.имя»), после перезагрузки мира — ждать воскрешённый вопрос.
# Правки §7 и §11 — у владельца.
from kernel.activities.errors import ActivityNotFoundError
from kernel.entities.activity import ToolActivity, ToolLaunchParams
from kernel.rules import kit
from kernel.rules.errors import AssertionUnavailableError
from kernel.tools import NotInToolBodyError
from sync.async_floor import AsyncManualResetEvent
from sync.atomic import Atomic
from sync.base import running_loop_or_none

from modules.gui import state, texts
from modules.gui.assertions import answers

NAME = 'gui.user_confirmed'
ASK = 'ask_user'
#: Квант ожидания: страховка к побудке (исход ставит событие), проверка «вопрос ещё жив».
QUANTUM_S = 5
#: Длина значения аргумента в вопросе — длиннее обрезается с пометкой (вопрос читает человек, не программа).
ARGUMENT_CHARS = 600

#: Исходы ожидания: `('answer', текст)`, `('timeout', секунд)`, `('dropped',)`, `('no_window',)`, `('failed', текст)`.
ANSWER, TIMEOUT, DROPPED, NO_WINDOW, FAILED = 'answer', 'timeout', 'dropped', 'no_window', 'failed'


class Pending:
    """Ожидание ответа на один вызов: исход (ставится один раз), id вопроса, «вопрос рождается», побудка."""

    __slots__ = ('outcome', 'ask_id', 'creating', 'event', 'loop')

    def __init__(self):
        self.outcome = Atomic(None)
        self.ask_id = Atomic(None)
        self.creating = Atomic(False)
        self.event = AsyncManualResetEvent(name='gui.user_confirmed')
        self.loop = running_loop_or_none()

    def resolve(self, outcome):
        """Исход — первый поставленный; остальные не меняют его."""
        self.outcome.compare_exchange(None, outcome)
        self.wake()

    def wake(self):
        if self.loop is not None:
            self.event.set_from_thread(self.loop)
        else:
            self.event.set()


def _pending(checked_id):
    """Ожидание вызова; заодно убрать ожидания уже ушедших проверяемых активностей (их немного — по живым вопросам)."""
    ctx = state.CTX
    for key in state.CONFIRMS.keys_snapshot():
        if key != checked_id and ctx.kernel_find_activity_atomic(key) is None:
            state.CONFIRMS.try_remove(key)
    return state.CONFIRMS.get_or_add(checked_id, Pending)


def publish(asker_id, outcome):
    """Итог `ask_user` — ожиданию живой инструментальной активности-эмиттера, в том числе комнаты.
    Если проверка после вливания снимка ещё не завела ожидание, заводим его здесь."""
    asker = state.CTX.kernel_find_activity_atomic(asker_id)
    if isinstance(asker, ToolActivity):
        state.CONFIRMS.get_or_add(asker_id, Pending).resolve(outcome)


# --- вопрос ---

def _windows(room_id):
    """Есть ли открытое окно, в зоне которого эта комната: живой сервер gui с подключённым потоком."""
    for _activity_id, server in state.SERVERS.snapshot():
        if server.is_alive() and server.broadcaster.has_streams() and server.in_zone(room_id):
            return True
    return False


def _live_ask(checked_id):
    """Живой дочерний `ask_user` проверяемой активности (после вливания снимка — воскрешённый) или `None`."""
    ctx = state.CTX
    for activity_id in ctx.kernel_get_activities_of_tool_atomic(ASK):
        try:
            if ctx.kernel_get_activity_info_atomic(activity_id).emitter_id == checked_id:
                return activity_id
        except ActivityNotFoundError:
            continue
    return None


def _value(value):
    text = str(value)
    return text if len(text) <= ARGUMENT_CHARS else text[:ARGUMENT_CHARS] + '…'


def question_of(tool_name, arguments, caller):
    """Текст вопроса: какой тул, кто просит, аргументы вызова (как записаны в активности — секреты заглушкой)."""
    lines = [texts.text('confirm_question', tool=tool_name, caller=caller.value if caller is not None else '—')]
    if arguments:
        lines.append(texts.text('confirm_arguments'))
        lines += [f'{name} = {_value(value)}' for name, value in arguments]
    return '\n'.join(lines)


async def _ask_task(pending, checked_id, room_id, question):
    """Задача модуля gui: дождаться снятия паузы и родить `ask_user` дочерним у проверяемой активности."""
    ctx = state.CTX
    try:
        await ctx.kernel_wait_world_resumed_async()
        if ctx.kernel_find_activity_atomic(checked_id) is None:
            pending.resolve((DROPPED,))
            return
        if not _windows(room_id):
            pending.resolve((NO_WINDOW,))
            return
        variants = '\n'.join((texts.text('confirm_allow'), texts.text('confirm_deny')))
        ask_id = ctx.kernel_create_tool_activity_atomic(
            checked_id, ToolLaunchParams(ASK, (('question', question), ('variants', variants))))
        pending.ask_id.set(ask_id)
    except Exception as error:
        pending.resolve((FAILED, f'{type(error).__name__}: {error}'))
        raise                                          # доклад ядра (задача модуля упала) — с виновником gui
    finally:
        pending.creating.set(False)
        pending.wake()


def _start(pending, checked):
    """Вопроса ещё нет — родить (один на ожидание); после вливания снимка — найти воскрешённый."""
    if pending.ask_id.get() is not None or pending.creating.get():
        return
    found = _live_ask(checked.id)
    if found is not None:
        pending.ask_id.compare_exchange(None, found)
        return
    if pending.creating.compare_exchange(False, True) is not False:
        return
    question = question_of(checked.tool_name, tuple(checked.arguments), checked.emitter_id)
    state.CTX.kernel_spawn_task_non_atomic(_ask_task, pending, checked.id, checked.room_id, question,
                                           name='user_confirmed.ask')


# --- утверждение ---

def _verdict(ctx, outcome):
    kind = outcome[0]
    if kind == ANSWER:
        decision = answers.classify(outcome[1])
        if decision == answers.YES:
            return True
        if decision == answers.NO:
            return kit.fail(ctx, 'человек не разрешил этот вызов', 'the human did not allow this call')
        return kit.fail(ctx, f'человек ответил непонятно («{outcome[1]}») — вызов не разрешён',
                        f'the human answered unclearly («{outcome[1]}») — the call is not allowed')
    if kind == TIMEOUT:
        return kit.fail(ctx, f'человек не ответил за {outcome[1]} секунд — вызов не разрешён',
                        f'the human did not answer within {outcome[1]} seconds — the call is not allowed')
    if kind == NO_WINDOW:
        return kit.fail(ctx, 'спросить некого: окно интерфейса не открыто — вызов не разрешён',
                        'there is no one to ask: the interface window is not open — the call is not allowed')
    if kind == DROPPED:
        return kit.fail(ctx, 'вопрос человеку снят — вызов не разрешён',
                        'the question to the human was withdrawn — the call is not allowed')
    return kit.fail(ctx, f'спросить человека не удалось ({outcome[1]}) — вызов не разрешён',
                    f'could not ask the human ({outcome[1]}) — the call is not allowed')


async def body_async(argument, ctx=None):
    """Спросить человека о текущем вызове и дождаться ответа (вечного ожидания нет: квант + проверка «вопрос жив»;
    срок ответа держит сам `ask_user`)."""
    if ctx is not None and ctx.context.prospective:
        raise AssertionUnavailableError(ctx.text('подтверждение человека доступно при запуске',
                                                'human confirmation requires an actual launch'))
    module = state.CTX
    try:
        checked = module.kernel_get_current_activity_atomic()
    except NotInToolBodyError:
        return kit.fail(ctx, 'спрашивать не о чем: проверка идёт не при запуске тула',
                        'nothing to ask about: the check does not run at a tool launch')
    pending = _pending(checked.id)
    while True:
        outcome = pending.outcome.get()
        if outcome is not None:
            return _verdict(ctx, outcome)
        _start(pending, checked)
        ask_id = pending.ask_id.get()
        if ask_id is not None and module.kernel_find_activity_atomic(ask_id) is None:
            # вопрос ушёл: исход мог встать перед уходом — он главнее; нет — снят без ответа
            pending.resolve((DROPPED,))
            continue
        quantum = module.kernel_create_stopwatch_atomic(QUANTUM_S)
        if await quantum.wait_async(pending.event):
            pending.event.clear()


def never(argument, **params):
    """Синхронного ответа нет никогда: ответ знает только человек (v26.187)."""
    return False


def unreachable(argument, ctx=None, **params):
    raise RuntimeError('синхронный прогон user_confirmed недостижим: can_run_sync всегда отвечает «нет»')


ASSERTIONS = (
    dict(name=NAME, body=unreachable, schema=(), sync_allowed=False,
         description='вызов разрешил человек: вопрос в окне интерфейса (дочерний ask_user), ответ «да»',
         prose={'ru': lambda params: 'вызов разрешил человек', 'en': lambda params: 'the human allowed the call'},
         can_run_sync=never, body_async=body_async),
)
