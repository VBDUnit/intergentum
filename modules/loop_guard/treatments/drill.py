# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сверло (П2 канона): вырезать повтор из контекста. Сила растёт с попыткой, ось «сила ↔ сохранность состояния»:
сверло сильнее — теряется больше работы агента. Потолок силы — параметр политики (`max_drill_level`), не лестницы:
шаг сильнее потолка бьёт на потолке. Удар на потолке взводит инцидент: рецидив после него — ситуационная петля (П3),
дальше сверлить бессмысленно.

- `drill_keep_first` — повторы, первое вхождение остаётся;
- `drill_all` — повторы вместе с первым вхождением (рецидив доказал, что затравка — тоже зараза);
- `drill_tail` — весь хвост от точки коллапса: в потоке — от начала повтора до конца поля; в ленте — свои сообщения
  повтора до конца ленты;
- `rebuild` — пересборка (`REBUILD` канона): хвост как у `drill_tail`, а старая история до петли сжимается модулем
  сжатия (`compress_feed`) политикой «против петель» из файла модуля `rebuild/anti_loop.yaml` (передаётся структурой —
  договор модуля сжатия): «якорь + разреженная старая история + очищенный хвост». Запрос, после которого началась
  петля, не сжимается (`keep` сообщений перед петлёй, умолчание 1). Модуля сжатия нет — замена `drill_tail`.

В потоке ответ агента обрывается до сверла (шаг `abort`), поток за это время успевает дописать ещё копий — поэтому
повтор ищется заново по окончательному тексту поля (детектором повторений ядра, блок не короче прицела). Замена —
копией чанка ядра и «сравнить и заменить» по тем же чанкам (`pitfalls.md`, чужая мета чанка: мета инференса на поле
сохраняется); не сошлось — перечитать и снова. В ленте удаляются только свои сообщения агента; чужие и ответы тулов
(слоты — механика ядра) не трогаются."""
from kernel.activities import ContentComparison, MessageNotFoundError
from kernel.modules.model import FUNCTION_ASYNC
from modules.loop_guard import state
from modules.loop_guard.detectors.base import FeedTarget, StreamTarget
from modules.loop_guard.treatments.base import Treatment

KEEP_FIRST = 'keep_first'
ALL = 'all'
TAIL = 'tail'
REBUILD = 'rebuild'
#: Уровни силы сверла от слабого к сильному (потолок политики — один из них).
DRILL_LEVELS = (KEEP_FIRST, ALL, TAIL, REBUILD)
COMPRESS = 'compress'
COMPRESS_FUNCTION = 'compress_feed'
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
        _hit(cure, min(level, TAIL, key=DRILL_LEVELS.index))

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


class Rebuild(Drill):
    name = 'rebuild'
    level = REBUILD
    fallback = 'drill_tail'
    badge = 'drip'

    def missing(self, cure):
        absent = super().missing(cure)
        if absent:
            return absent
        ctx = cure.ctx
        if not ctx.kernel_module_exists_atomic(COMPRESS):
            return 'модуля сжатия'
        functions = {info.name: info.function_class for info in ctx.kernel_get_module_public_functions_atomic(COMPRESS)}
        return '' if functions.get(COMPRESS_FUNCTION) == FUNCTION_ASYNC else 'сжатия ленты у модуля сжатия'

    async def apply(self, cure, step):
        level = self.effective(cure)
        cure.armed = cure.armed or level == cure.policy.max_drill
        if level != REBUILD:
            _hit(cure, level)                           # потолок политики ниже пересборки — бьёт на потолке
            return
        history_end = _before_loop(cure, step.get('keep', 1))
        _hit(cure, TAIL)
        if history_end is not None:
            await cure.ctx.kernel_call_module_function_async(COMPRESS, COMPRESS_FUNCTION, cure.agent_id, None,
                                                             history_end, state.ANTI_LOOP)


def _hit(cure, level):
    target = cure.verdict.target
    if isinstance(target, StreamTarget):
        _trim(cure.ctx, cure.agent_id, target, level)
    elif isinstance(target, FeedTarget):
        for message_id in (target.message_ids if level == KEEP_FIRST else target.covered):
            try:
                cure.ctx.kernel_remove_message_atomic(cure.agent_id, message_id)
            except MessageNotFoundError:
                continue                                 # уже нет (сжатие, правка) — сверлить нечего


def _before_loop(cure, keep):
    """Последнее сообщение старой истории: перед петлёй остаётся `keep` сообщений нетронутыми (запрос, после которого
    началась петля) → id или `None` (истории нет)."""
    target = cure.verdict.target
    anchor = target.message_id if isinstance(target, StreamTarget) else (target.covered[0] if isinstance(
        target, FeedTarget) and target.covered else None)
    ids = [message.id for message in cure.ctx.kernel_get_feed_snapshot_non_atomic(cure.agent_id).messages]
    if anchor not in ids:
        return None
    end = ids.index(anchor) - 1 - keep
    return ids[end] if end >= 0 else None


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
