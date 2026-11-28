# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Печать вызовов тулов лентой своей GUI-активности и ловля итога (ТЗ gui §9.3; канон: действие человека, меняющее
мир, — вызов тула от имени GUI-активности с её правами).

1. **Печать.** Текст — `kernel_generate_tool_call_text_atomic`; двоичные вложения можно добавить в то же сообщение.
   Если части аргумента содержат текст браузера, данные идут отдельным сообщением с `import=gui`, а вызов ссылается
   на них по имени. Оба сообщения добавляются одной операцией. Распознаватель отвечает под вызовом слотом
   (тул запущен) или отказом (`recognizer.refused`). Под вызовом ничего — отказ `unrecognized`.
2. **Итог.** Слот заполняет пересылка, когда тул закончил. Проверка — каждым тактом трансляции, пока есть ждущие
   вызовы (канон: итог — из своего потока кадров, не событиями): слот с чанками — итог; `tool_noop` на нём — `already`.
   Тул умер, а слот пуст ещё такт — `no_answer` (пересылки нет).
3. **Рождённая активность.** Агент, рождённый тулом (у `create_agent` — новый агент), — живой потомок GUI-активности, у
   которого ближайшая карточка родословной — инструментальная вызова. Текст ответа тула не разбирается никогда.
4. **Ротация.** В ленте остаются вызов, его ответ и данные аргумента, если были отдельно. Хвост — последние
   `[feed].keep_last` вызовов (ленту инструментальной активности ротирует сам бекенд)."""
import dataclasses

from kernel.activities.errors import ActivityNotFoundError, MessageNotFoundError
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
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
    __slots__ = ('message_ids', 'slot_id', 'tool_activity', 'done', 'outcome', 'idle')

    def __init__(self, message_ids, slot_id, tool_activity):
        self.message_ids = message_ids
        self.slot_id = slot_id
        self.tool_activity = tool_activity
        self.done = AsyncManualResetEvent(name=f'gui-call:{message_ids[-1].value}')
        self.outcome = None
        self.idle = 0


class Calls:
    def __init__(self, ctx, activity_id, alive):
        self._ctx = ctx
        self._activity_id = activity_id
        self._alive = alive
        #: Ждущие итога: id сообщения-вызова → `_Pending`.
        self._pending = ConcurrentDict(name='gui-pending-calls')
        #: Сообщения завершённых вызовов по порядку — для ротации хвоста.
        self._finished = ConcurrentQueue(name='gui-finished-calls')

    def has_pending(self):
        return self._pending.size() > 0

    def _feed(self):
        return self._ctx.kernel_get_feed_snapshot_non_atomic(self._activity_id).messages

    async def run(self, tool, arguments, chunks=(), *, import_chunks=False):
        """Напечатать вызов и дождаться итога → `Outcome`."""
        text = self._ctx.kernel_generate_tool_call_text_atomic(tool, arguments)
        message = Message((TextChunk(text),) + (() if import_chunks else tuple(chunks)), author=self._activity_id)
        if import_chunks:
            data = Message(tuple(chunks), author=self._activity_id)
            data.meta.set(AREA_GLOBAL, 'import', 'gui')
            data.meta.set(AREA_GLOBAL, 'no_forward', True)
            message_ids = self._ctx.kernel_add_multi_messages_atomic(((self._activity_id, data),
                                                                     (self._activity_id, message)))
        else:
            message_ids = (self._ctx.kernel_add_message_atomic(self._activity_id, message),)
        call_id = message_ids[-1]
        answer = self._answer_under(call_id)
        if answer is None:
            outcome = Outcome(REFUSED, 'unrecognized', '')
            self._finish(message_ids)
            return outcome
        meta = _meta(answer)
        if meta.get(REFUSED_KEY):
            self._finish(message_ids + (answer.id,))
            return Outcome(REFUSED, 'denied', _text(answer))
        pending = _Pending(message_ids, answer.id, answer.author)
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
        self._pending.try_remove(pending.message_ids[-1])
        pending.outcome = outcome
        self._finish(pending.message_ids + (pending.slot_id,))
        pending.done.set()

    def _finish(self, message_ids):
        """Вызов закончен: в хвост идут все его сообщения вместе."""
        self._finished.enqueue(message_ids)
        keep = state.SETTINGS.feed.keep_last
        while self._finished.size() > keep:
            found, older = self._finished.try_dequeue()
            if not found:
                break
            for message_id in older:
                try:
                    self._ctx.kernel_remove_message_atomic(self._activity_id, message_id)
                except MessageNotFoundError:
                    pass                                 # сообщение уже удалено из ленты
