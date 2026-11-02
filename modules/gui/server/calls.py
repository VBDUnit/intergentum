# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Печать вызовов тулов лентой своей GUI-активности и ловля итога (ТЗ gui §9.3; канон: действие человека, меняющее
мир, — вызов тула от имени GUI-активности с её правами).

1. **Печать.** Текст — `kernel_generate_tool_call_text_atomic`; сообщение — текстом и чанками вложений за ним; в свою
   ленту — `kernel_add_message_atomic`. Распознаватель отвечает в той же операции: под вызовом — слот (тул запущен; автор
   слота — его инструментальная активность) либо заполненный отказ (`recognizer.refused`). Под вызовом ничего —
   распознавателя нет или вызов не опознан: отказ `unrecognized`.
2. **Итог.** Слот заполняет пересылка, когда тул закончил. Проверка — каждым тактом трансляции, пока есть ждущие
   вызовы (канон: итог — из своего потока кадров, не событиями): слот с чанками — итог; `tool_noop` на нём — `already`.
   Тул умер, а слот пуст ещё такт — `no_answer` (пересылки нет).
3. **Рождённая активность.** Агент, рождённый тулом (у `create_agent` — новый агент), — живой потомок GUI-активности, у
   которого ближайшая карточка родословной — инструментальная вызова. Текст ответа тула не разбирается никогда.
4. **Ротация.** После итога пара «вызов + ответ» остаётся в ленте, хвост — последние `[feed].keep_last` пар; старые —
   удаляются (лента инструментальной активности сжатием не трогается — бекенд ротирует сам)."""
import dataclasses

from kernel.activities.errors import ActivityNotFoundError, MessageNotFoundError
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from sync.async_floor import AsyncManualResetEvent
from sync.collections_concurrent import ConcurrentDict, ConcurrentQueue

from modules.gui import state

ANSWER_KEY = 'answer'
REFUSED_KEY = 'recognizer.refused'
NOOP_KEY = 'tool_noop'

DONE = 'done'
REFUSED = 'refused'
ERROR = 'error'


@dataclasses.dataclass(frozen=True)
class Outcome:
    """Итог вызова: `status` (`done` / `refused` / `error`), `reason` (код `protocol.md` §7 или `None`), текст ответа
    тула или отказа, рождённая активность (id текстом или `None`), не текстовые чанки ответа (тело файла у
    `read_binary_file` — для команды `fs_read`)."""
    status: str
    reason: str | None
    text: str
    activity: str | None = None
    chunks: tuple = ()


def _meta(message):
    return {key.name: value for key, value in message.meta}


def _text(message):
    return ''.join(chunk.text for chunk in message.chunks if hasattr(chunk, 'text'))


class _Pending:
    __slots__ = ('call_id', 'slot_id', 'tool_activity', 'done', 'outcome', 'idle')

    def __init__(self, call_id, slot_id, tool_activity):
        self.call_id = call_id
        self.slot_id = slot_id
        self.tool_activity = tool_activity
        self.done = AsyncManualResetEvent(name=f'gui-call:{call_id.value}')
        self.outcome = None
        self.idle = 0


class Calls:
    def __init__(self, ctx, activity_id, alive):
        self._ctx = ctx
        self._activity_id = activity_id
        self._alive = alive
        #: Ждущие итога: id сообщения-вызова → `_Pending`.
        self._pending = ConcurrentDict(name='gui-pending-calls')
        #: Завершённые пары по порядку — для ротации хвоста.
        self._finished = ConcurrentQueue(name='gui-finished-calls')

    def has_pending(self):
        return self._pending.size() > 0

    def _feed(self):
        return self._ctx.kernel_get_feed_snapshot_non_atomic(self._activity_id).messages

    async def run(self, tool, arguments, chunks=()):
        """Напечатать вызов и дождаться итога → `Outcome`."""
        text = self._ctx.kernel_generate_tool_call_text_atomic(tool, arguments)
        message = Message((TextChunk(text),) + tuple(chunks), author=self._activity_id)
        call_id = self._ctx.kernel_add_message_atomic(self._activity_id, message)
        answer = self._answer_under(call_id)
        if answer is None:
            outcome = Outcome(REFUSED, 'unrecognized', '')
            self._finish(call_id, None)
            return outcome
        meta = _meta(answer)
        if meta.get(REFUSED_KEY):
            self._finish(call_id, answer.id)
            return Outcome(REFUSED, 'denied', _text(answer))
        pending = _Pending(call_id, answer.id, answer.author)
        self._pending.set(call_id, pending)
        await pending.done.wait(self._alive)
        return pending.outcome

    def _answer_under(self, call_id):
        """Сообщение-ответ сразу под вызовом (слот или отказ) — ставит распознаватель в той же операции."""
        feed = self._feed()
        for index, item in enumerate(feed):
            if item.id == call_id:
                if index + 1 < len(feed) and _meta(feed[index + 1]).get(ANSWER_KEY):
                    return feed[index + 1]
                return None
        return None

    def check(self):
        """Такт: дозаполненные слоты — итог; тул умер, а слот пуст и следующий такт — `no_answer`."""
        if not self.has_pending():
            return
        try:
            feed = {item.id: item for item in self._feed()}
        except ActivityNotFoundError:
            return                                           # своей активности уже нет — тело гаснет
        for call_id, pending in self._pending.snapshot():
            slot = feed.get(pending.slot_id)
            if slot is None:
                self._resolve(pending, Outcome(ERROR, 'no_answer', ''))
                continue
            if slot.chunks:
                meta = _meta(slot)
                if meta.get(NOOP_KEY):
                    outcome = Outcome(REFUSED, 'already', _text(slot))
                else:
                    outcome = Outcome(DONE, None, _text(slot), self._born(pending.tool_activity),
                                      tuple(chunk for chunk in slot.chunks if not hasattr(chunk, 'text')))
                self._resolve(pending, outcome)
            elif not self._ctx.kernel_activity_exists_atomic(pending.tool_activity):
                pending.idle += 1
                if pending.idle > 1:
                    self._resolve(pending, Outcome(ERROR, 'no_answer', ''))

    def _born(self, tool_activity):
        """Живой потомок GUI-активности, чья ближайшая карточка родословной — инструментальная вызова."""
        for activity_id in self._ctx.kernel_get_descendants_atomic(self._activity_id):
            lineage = self._ctx.kernel_get_activity_info_atomic(activity_id).lineage
            if lineage and lineage[-1].activity_id == tool_activity:
                return activity_id.value
        return None

    def _resolve(self, pending, outcome):
        self._pending.try_remove(pending.call_id)
        pending.outcome = outcome
        self._finish(pending.call_id, pending.slot_id)
        pending.done.set()

    def _finish(self, call_id, answer_id):
        """Пара закончена — в хвост; хвост длиннее `[feed].keep_last` — старые пары из ленты."""
        self._finished.enqueue((call_id, answer_id))
        keep = state.SETTINGS.feed.keep_last
        while self._finished.size() > keep:
            found, pair = self._finished.try_dequeue()
            if not found:
                break
            for message_id in pair:
                if message_id is None:
                    continue
                try:
                    self._ctx.kernel_remove_message_atomic(self._activity_id, message_id)
                except MessageNotFoundError:
                    pass                                 # уже удалили (правка ленты человеком) — пары нет, и ладно
