# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сверло, первая сила (`DRILL_KEEP_FIRST`, П2 канона): вырезать повторы, оставив первое вхождение.

- В потоке: ответ агента обрывается до сверла (шаг `abort` такта), поток за это время успевает дописать ещё копий —
  поэтому повтор ищется заново по окончательному тексту поля (детектором повторений ядра, блок не короче прицела), и
  поле обрезается до конца первого вхождения. Замена — копией чанка ядра и «сравнить и заменить» по тем же чанкам
  (`pitfalls.md`, чужая мета чанка: мета инференса на поле сохраняется). Не сошлось — перечитать и снова.
- В ленте: свои сообщения-копии удаляются, первое остаётся. Чужие сообщения и ответы тулов не трогаются.
Сверлу по ленте целиком (`DRILL_ALL`, `DRILL_TAIL`) — этап 2."""
from kernel.activities import ContentComparison, MessageNotFoundError
from modules.loop_guard.detectors.base import FeedTarget, StreamTarget
from modules.loop_guard.treatments.base import Treatment

FIELD_KEY = 'inference.field'
FIELD_CONTENT = 'content'
SAME_CHUNKS = ContentComparison(identity=True)
#: Попыток «сравнить и заменить», пока поле меняют другие (в норме хватает одной: генерация уже оборвана).
ATTEMPTS = 3


class DrillKeepFirst(Treatment):
    name = 'drill_keep_first'
    badge = 'drill'

    async def apply(self, cure, step):
        target = cure.verdict.target
        if isinstance(target, StreamTarget):
            _trim(cure.ctx, cure.agent_id, target)
        elif isinstance(target, FeedTarget):
            for message_id in target.message_ids:
                try:
                    cure.ctx.kernel_remove_message_atomic(cure.agent_id, message_id)
                except MessageNotFoundError:
                    continue                             # уже нет (сжатие, правка) — сверлить нечего


def _field(chunk):
    found, value = chunk.meta.find_visible(FIELD_KEY)
    return value if found and isinstance(value, str) else FIELD_CONTENT


def _trim(ctx, agent_id, target):
    for _ in range(ATTEMPTS):
        try:
            message = ctx.kernel_get_message_atomic(agent_id, target.message_id)
        except MessageNotFoundError:
            return
        chunks = message.chunks_non_atomic()
        index = next((number for number in range(len(chunks) - 1, -1, -1)
                      if hasattr(chunks[number], 'text') and _field(chunks[number]) == target.field), None)
        if index is None:
            return
        text = chunks[index].text
        repetition = ctx.kernel_find_repetition_atomic(text[-8192:], target.period, 2)
        if repetition is None:
            return
        cut = len(text) - repetition.length + repetition.period
        new = list(chunks)
        new[index] = ctx.kernel_copy_chunk_atomic(chunks[index], content=text[:cut])
        exchanged, _current = ctx.kernel_compare_exchange_message_content_atomic(
            agent_id, target.message_id, tuple(new), chunks, comparison=SAME_CHUNKS)
        if exchanged:
            return
