# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сверло (П2 канона): вырезать повтор из контекста. Сила растёт с попыткой, ось «сила ↔ сохранность состояния»:
сверло сильнее — теряется больше работы агента. Потолок силы — параметр политики (`max_drill_level`), не лестницы:
шаг сильнее потолка бьёт на потолке. Удар на потолке взводит инцидент: рецидив после него — ситуационная петля (П3),
дальше сверлить бессмысленно.

- `drill_keep_first` — повторы, первое вхождение остаётся;
- `drill_all` — повторы вместе с первым вхождением (рецидив доказал, что затравка — тоже зараза);
- `drill_tail` — весь хвост от точки коллапса: в потоке — от начала повтора до конца поля; в ленте — свои сообщения
  повтора до конца ленты.

В потоке ответ агента обрывается до сверла (шаг `abort`), поток за это время успевает дописать ещё копий — поэтому
повтор ищется заново по окончательному тексту поля (детектором повторений ядра, блок не короче прицела). Замена —
копией чанка ядра и «сравнить и заменить» по тем же чанкам (`pitfalls.md`, чужая мета чанка: мета инференса на поле
сохраняется); не сошлось — перечитать и снова. В ленте удаляются только свои сообщения агента; чужие и ответы тулов
(слоты — механика ядра) не трогаются. Пересборка ленты целиком (`REBUILD`) — этап 4."""
from kernel.activities import ContentComparison, MessageNotFoundError
from modules.loop_guard.detectors.base import FeedTarget, StreamTarget
from modules.loop_guard.treatments.base import Treatment

KEEP_FIRST = 'keep_first'
ALL = 'all'
TAIL = 'tail'
#: Уровни силы сверла от слабого к сильному (потолок политики — один из них).
DRILL_LEVELS = (KEEP_FIRST, ALL, TAIL)
FIELD_KEY = 'inference.field'
FIELD_CONTENT = 'content'
SAME_CHUNKS = ContentComparison(identity=True)
#: Попыток «сравнить и заменить», пока поле меняют другие (в норме хватает одной: генерация уже оборвана).
ATTEMPTS = 3
#: Хвост поля, в котором ищется повтор: потолок детектора повторений ядра.
TAIL_CHARS = 8192


class Drill(Treatment):
    badge = 'drill'
    level = KEEP_FIRST

    async def apply(self, cure, step):
        level = self.effective(cure)
        cure.armed = cure.armed or level == cure.policy.max_drill
        target = cure.verdict.target
        if isinstance(target, StreamTarget):
            _trim(cure.ctx, cure.agent_id, target, level)
        elif isinstance(target, FeedTarget):
            for message_id in (target.message_ids if level == KEEP_FIRST else target.covered):
                try:
                    cure.ctx.kernel_remove_message_atomic(cure.agent_id, message_id)
                except MessageNotFoundError:
                    continue                             # уже нет (сжатие, правка) — сверлить нечего

    def effective(self, cure):
        """Сила удара: шаг, но не сильнее потолка политики."""
        ceiling = DRILL_LEVELS.index(cure.policy.max_drill) if cure.policy.max_drill in DRILL_LEVELS else len(DRILL_LEVELS) - 1
        return DRILL_LEVELS[min(DRILL_LEVELS.index(self.level), ceiling)]


class DrillKeepFirst(Drill):
    name = 'drill_keep_first'
    level = KEEP_FIRST


class DrillAll(Drill):
    name = 'drill_all'
    level = ALL


class DrillTail(Drill):
    name = 'drill_tail'
    level = TAIL


def _field(chunk):
    found, value = chunk.meta.find_visible(FIELD_KEY)
    return value if found and isinstance(value, str) else FIELD_CONTENT


def _trim(ctx, agent_id, target, level):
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
        repetition = ctx.kernel_find_repetition_atomic(text[-TAIL_CHARS:], target.period, 2)
        if repetition is None:
            return
        start = len(text) - repetition.length
        cut = start + repetition.period if level == KEEP_FIRST else start
        new = list(chunks)
        new[index] = ctx.kernel_copy_chunk_atomic(chunks[index], content=text[:cut])
        exchanged, _current = ctx.kernel_compare_exchange_message_content_atomic(
            agent_id, target.message_id, tuple(new), chunks, comparison=SAME_CHUNKS)
        if exchanged:
            return
