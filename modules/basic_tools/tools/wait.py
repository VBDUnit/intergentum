# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тройка ожидания `wait_activity` / `wait_agent` / `wait_tool` — одно тело (арх §7, ТЗ 2.6 §2.6).

Устройство: сначала ждун — запись в индекс модуля (В3(б): две постоянные подписки модуля ищут ждущих по индексу), потом
проверка цели (смерть между проверкой и записью невозможна по построению). Таймаут и прогресс — секундомер ядра
(К-2): пауза мира срок не двигает. Прогресс — одно сообщение `tool_state` в собственной ленте, правится раз в
`[wait].progress_interval_sec`; по нему продолжается ожидание после загрузки снимка (остаток + фора)."""
import re

from kernel.activities.model import MERGE_KEEP
from kernel.entities.activity import ToolActivity
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from modules.basic_tools import state
from modules.basic_tools import texts
from modules.basic_tools.common import (INTERRUPT_ON_NEWER_KEY, MODULE, argument, find, in_my_room, is_agent,
                                            is_interrupt, is_tool_or_room, mark, me, message_text, own_marks,
                                            parse_id, parse_positive)
from sync.async_floor import AsyncManualResetEvent
from sync.base import running_loop_or_none

BACKGROUND_TOOL = 'run_in_background'
INFINITE = '∞'
#: Числа прогресса в тексте отметки — одна форма на оба языка (статичный шаблон из кода, не от агента).
PROGRESS_PATTERN = re.compile(r'(\d+)/(\d+|∞)')
UNLOADING = object()
EMPTY = object()


class Waiting:
    """Ждущее тело: цель, своя лента, событие побудки и две ячейки — «смерть цели + снимок последнего непустого»
    и «отмена оператором + причина» (заполняют синхронные обработчики модуля, будят из потока цикла)."""

    __slots__ = ('target_id', 'own_id', 'loop', 'event', 'death', 'cancel', 'interrupted')

    def __init__(self, target_id, own_id):
        self.target_id = target_id
        self.own_id = own_id
        self.loop = running_loop_or_none()
        self.event = AsyncManualResetEvent(name='basic_tools.wait')
        self.death = None
        self.cancel = None
        #: Под слотом ответа появилось чужое сообщение — сигнал модуля распознавания (канон v26.100).
        self.interrupted = False

    def wake(self):
        if self.loop is not None:
            self.event.set_from_thread(self.loop)
        else:
            self.event.set()


def register(waiting):
    state.WAITS.add_or_update(waiting.target_id, (waiting,), lambda current: current + (waiting,))
    state.WAITERS.set(waiting.own_id, waiting)


def unregister(waiting):
    """Снять только СВОЮ запись: после загрузки снимка тело той же активности воскрешается с новым ждуном под тем же
    id, а отменённое прежнее тело доходит до своего `finally` позже — чужую запись оно не трогает."""
    def drop(found, current):
        rest = tuple(w for w in (current or ()) if w is not waiting)
        return bool(rest), rest

    def drop_own(found, current):
        return (found and current is not waiting), current
    state.WAITS.update_or_remove(waiting.target_id, drop)
    state.WAITERS.update_or_remove(waiting.own_id, drop_own)


def wake_all(reason):
    """Выгрузка модуля: все ждущие просыпаются с обрывом."""
    for waiting in state.WAITERS.values_snapshot():
        waiting.cancel = reason
        waiting.wake()


def background_child(target):
    """Цель — `run_in_background` этого модуля: ждать не её, а запущенного ею ребёнка (потомок своей комнаты, чья
    последняя карточка родословной — эта активность); нет — `None`."""
    for child_id in state.CTX.kernel_get_descendants_atomic(target.id):
        child = find(child_id)
        if child is not None and child.lineage and child.lineage[-1].activity_id == target.id:
            return child
    return None


def resolve(me_activity, target_text, expected_kind):
    """Цель ожидания → `(активность, None)` либо `(None, текст ответа)` (ответ — уже завершена / отказ)."""
    target_id, refusal = parse_id(target_text)
    if refusal is not None:
        return None, refusal
    target = find(target_id)
    if target is None:
        return None, texts.text('already_finished', target=target_id.value)
    if isinstance(target, ToolActivity) and target.tool_owner == MODULE and target.tool_name == BACKGROUND_TOOL:
        target = background_child(target)
        if target is None:
            return None, texts.text('already_finished', target=target_id.value)
    if not in_my_room(me_activity, target):
        return None, texts.refusal('outside', target=target.id.value)
    if expected_kind == 'agent' and not is_agent(target):
        return None, texts.refusal('not_agent', target=target.id.value)
    if expected_kind == 'tool' and not is_tool_or_room(target):
        return None, texts.refusal('not_tool', target=target.id.value)
    return target, None


def progress_text(target_id, elapsed, total):
    return texts.text('progress', target=target_id.value, elapsed=int(elapsed),
                      total=INFINITE if total is None else int(total))


def parse_progress(me_activity):
    """Состояние по сообщению прогресса в собственной ленте: `(id сообщения, прошло, всего|None)` либо `None`."""
    marks = own_marks(me_activity)
    if not marks:
        return None
    found = PROGRESS_PATTERN.search(message_text(marks[-1]))
    if found is None:
        return None
    total = None if found.group(2) == INFINITE else int(found.group(2))
    return marks[-1].id, int(found.group(1)), total


def answer_finished(target_id, snapshot):
    if snapshot is EMPTY or snapshot is None:
        return texts.text('finished_empty', target=target_id.value)
    parts = [texts.text('finished', target=target_id.value), message_text(snapshot)]
    attachments = tuple(chunk for chunk in snapshot.chunks if not hasattr(chunk, 'text'))
    return (''.join(parts),) + attachments if attachments else ''.join(parts)


async def wait_for(me_activity, target, total, *, progress_id=None, already=0, waiting=None, capped=False):
    """Собственно ожидание: ждун → проверка → прогресс → цикл по секундомеру ядра → ответ. `waiting` — ждун,
    зарегистрированный заранее (восстановление из снимка: под замком вливания, чтобы смерть цели между вливанием и
    первой строкой тела не потерялась); нет — регистрируется здесь."""
    if waiting is None:
        waiting = Waiting(target.id, me_activity.id)
        register(waiting)
    elif waiting.loop is None:
        waiting.loop = running_loop_or_none()
    try:
        if not state.CTX.kernel_activity_exists_atomic(target.id) and waiting.death is None:
            return texts.text('already_finished', target=target.id.value)
        if any(is_interrupt(message) for message in state.CTX.kernel_get_feed_messages_non_atomic(me_activity.id)):
            return texts.text('interrupted')         # сигнал лёг раньше, чем ждун встал в индекс
        remaining = None if total is None else max(0, total - already)
        stopwatch = state.CTX.kernel_create_stopwatch_atomic(remaining)
        interval = state.SETTINGS.wait.progress_interval_sec
        if progress_id is None:
            progress_id = me_activity.feed.add_message_atomic(mark(me_activity, progress_text(target.id, already, total)))
        while True:
            quantum = interval if remaining is None else min(interval, max(0, remaining - stopwatch.elapsed))
            slice_watch = state.CTX.kernel_create_stopwatch_atomic(quantum if quantum > 0 else interval)
            woke = await slice_watch.wait_async(waiting.event)
            if waiting.death is not None:
                return answer_finished(target.id, waiting.death)
            if waiting.interrupted:
                return texts.text('interrupted')
            if waiting.cancel is not None:
                if waiting.cancel is UNLOADING:
                    return texts.text('unloading')
                return texts.text('cancelled') + (f': {waiting.cancel}' if waiting.cancel else '')
            if woke:
                waiting.event.clear()
            if remaining is not None and stopwatch.expired:
                if capped:
                    return texts.text('wait_ceiling', target=target.id.value, seconds=int(total))
                return texts.text('timed_out', target=target.id.value, seconds=int(total))
            me_activity.feed.replace_message_content_atomic(
                progress_id, Message((TextChunk(progress_text(target.id, already + stopwatch.elapsed, total)),)), MERGE_KEEP)
    finally:
        unregister(waiting)


async def _wait_impl(target_activity_id, timeout_sec, expected_kind):
    me_activity = me()
    seconds, refusal = parse_positive('timeout_sec', timeout_sec, None)
    if refusal is not None:
        return refusal
    target, answer = resolve(me_activity, target_activity_id, expected_kind)
    if answer is not None:
        return answer
    ceiling = state.SETTINGS.wait.max_timeout_sec
    if seconds is None or seconds > ceiling:              # вечного ожидания нет (решение архитектора 26.10)
        return await wait_for(me_activity, target, ceiling, capped=True)
    return await wait_for(me_activity, target, seconds)


def prepare_resume(tool_activity, target_activity_id):
    """Под замком вливания снимка (`restore_tool_state`): ждун цели регистрируется сразу — смерть цели после этого
    момента ляжет в него, а не пропадёт до старта тела; цель не разбирается — ждуна нет, тело ответит отказом."""
    target_id, refusal = parse_id(target_activity_id)
    if refusal is not None:
        return None
    waiting = Waiting(target_id, tool_activity.id)
    register(waiting)
    return waiting


async def resume(me_activity, target_activity_id, timeout_sec, expected_kind, waiting):
    """Продолжение после загрузки снимка: остаток по сообщению прогресса + фора; прогресса нет — с полного таймаута.
    Цель уже умерла, но смерть поймана ждуном — честный ответ с её последним непустым сообщением."""
    try:
        seconds, refusal = parse_positive('timeout_sec', timeout_sec, None)
        if refusal is not None:
            return refusal
        target, answer = resolve(me_activity, target_activity_id, expected_kind)
        if answer is not None:
            if waiting is not None and waiting.death is not None:
                return answer_finished(waiting.target_id, waiting.death)
            return answer
        if waiting is not None and waiting.target_id != target.id:
            unregister(waiting)
            waiting = None
        progress = parse_progress(me_activity)
        if progress is None:
            return await wait_for(me_activity, target, seconds, waiting=waiting)
        progress_id, elapsed, total = progress
        grace = state.SETTINGS.wait.restore_grace_sec
        return await wait_for(me_activity, target, None if total is None else total + grace, progress_id=progress_id,
                              already=elapsed, waiting=waiting)
    finally:
        if waiting is not None:
            unregister(waiting)


async def wait_activity(target_activity_id, timeout_sec=None):
    return await _wait_impl(target_activity_id, timeout_sec, None)


async def wait_agent(target_activity_id, timeout_sec=None):
    return await _wait_impl(target_activity_id, timeout_sec, 'agent')


async def wait_tool(target_activity_id, timeout_sec=None):
    return await _wait_impl(target_activity_id, timeout_sec, 'tool')


#: Чужое сообщение под слотом ответа прерывает ожидание (канон v26.100): агент, который ждёт, не глохнет.
INTERRUPTIBLE = ((INTERRUPT_ON_NEWER_KEY, True),)
EXPECTED_KINDS = {'wait_activity': None, 'wait_agent': 'agent', 'wait_tool': 'tool'}
ARGUMENTS = (argument('target_activity_id', 'id активности своей комнаты, которую ждать',
                      'id of the activity of your room to wait for'),
             argument('timeout_sec', 'таймаут в секундах; нет или больше предела — ждать предел (настройка), потом '
                      'можно ждать снова', 'timeout in seconds; none or above the ceiling — wait the ceiling (a setting), '
                      'then you may wait again', optional=True))
WAIT_ACTIVITY = dict(
    name='wait_activity',
    description={'ru': 'Дождаться завершения активности своей комнаты и получить её последнее непустое сообщение.',
                 'en': 'Wait until an activity of your room finishes and get its last non-empty message.'},
    arguments=ARGUMENTS, required=True, default_timeout=0, meta=INTERRUPTIBLE)
WAIT_AGENT = dict(
    name='wait_agent',
    description={'ru': 'Дождаться завершения агента своей комнаты и получить его последнее непустое сообщение.',
                 'en': 'Wait until an agent of your room finishes and get its last non-empty message.'},
    arguments=ARGUMENTS, required=True, default_timeout=0, meta=INTERRUPTIBLE)
WAIT_TOOL = dict(
    name='wait_tool',
    description={'ru': 'Дождаться завершения тула или комнаты своей комнаты и получить последнее непустое сообщение.',
                 'en': 'Wait until a tool or a room of your room finishes and get the last non-empty message.'},
    arguments=ARGUMENTS, required=True, default_timeout=0, meta=INTERRUPTIBLE)

TOOLS = ((WAIT_ACTIVITY, wait_activity), (WAIT_AGENT, wait_agent), (WAIT_TOOL, wait_tool))
