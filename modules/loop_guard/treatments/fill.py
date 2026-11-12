# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пломба (П2 канона): сообщение агенту в высверленное место. Короткая (`FILL_TEXT_S`, ~40–80 токенов) — точная
инструкция из банка: был повтор, он вырезан, сделай следующий шаг или заверши задачу.

Сообщение: без автора, говорящий для инференса — «страж зацикливаний» (`inference.author_override = user` и
`inference.from`, как замечания распознавателя); `no_forward` — пломба не уезжает результатом умершего агента
(`pitfalls.md` §0е); `loop_guard.incident` — номер инцидента (пломбу находят при рецидиве). Сжимается как обычное
сообщение (решение владельца 12.11, живучесть `RE_INJECT`). Ложится последней в такте и будит генерацию сама: инференс
видит чужую реплику. Антидубль — текст, уже применённый в инциденте, не берётся снова."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.notifications import SEVERITY_WARNING
from modules.loop_guard import texts
from modules.loop_guard.treatments.base import Treatment

AUTHOR_OVERRIDE_KEY = 'inference.author_override'
AUTHOR_OVERRIDE_USER = 'user'
FROM_KEY = 'inference.from'
NO_FORWARD_KEY = 'no_forward'
INCIDENT_KEY = 'loop_guard.incident'
#: Знаков балласта длинной пломбы по умолчанию: ~900 токенов (4 знака на токен; с инструкцией и рамкой — около тысячи) — доза спеки (≥ ~1000).
DEFAULT_LONG_CHARS = 3600


def put(cure, text):
    """Пломба — в ленту агента последней (будит генерацию сама)."""
    message = Message((TextChunk(text),))
    message.meta.set(AREA_GLOBAL, AUTHOR_OVERRIDE_KEY, AUTHOR_OVERRIDE_USER)
    message.meta.set(AREA_GLOBAL, FROM_KEY, texts.first('from'))
    message.meta.set(AREA_GLOBAL, NO_FORWARD_KEY, True)
    message.meta.set(AREA_SEMILOCAL, INCIDENT_KEY, cure.number)
    cure.ctx.kernel_add_message_atomic(cure.agent_id, message)


def instruction(cure):
    index, text = texts.choose('heal_short', cure.used_before + tuple(cure.used))
    cure.used.append(index)
    return text


class FillTextShort(Treatment):
    name = 'fill_text_s'
    badge = 'pill'

    async def apply(self, cure, step):
        put(cure, instruction(cure))


class FillTextLong(Treatment):
    """Длинная пломба (`FILL_TEXT_L`, П2 канона): ~1000–1500 токенов — инструкция и РАЗНОРОДНЫЙ балласт (разнородное
    держит выход лучше монотонного [замер Kaplanski]): вступление «дальше — не относящийся к задаче текст», куски из
    банка `ballast` в случайном порядке, пока не набрано `chars` знаков, и замыкание «вернись к задаче». Объём — чтобы
    разорвать привычку к повтору: короткая инструкция с ней не справилась (это такт после короткой)."""
    name = 'fill_text_l'
    fallback = 'fill_text_s'
    badge = 'pill'

    async def apply(self, cure, step):
        ctx = cure.ctx
        target = int(step.get('chars', DEFAULT_LONG_CHARS))
        pieces = list(texts.variants('ballast'))
        chosen = []
        size = 0
        while pieces and size < target:
            index = min(int(ctx.kernel_random_float_atomic() * len(pieces)), len(pieces) - 1)
            piece = pieces.pop(index)
            chosen.append(piece)
            size += len(piece)
        _index, intro = texts.choose('ballast_intro')
        _index, outro = texts.choose('ballast_outro')
        put(cure, '\n\n'.join([instruction(cure), intro] + chosen + [outro]))


class SuggestPivot(Treatment):
    """Ситуационная петля (П3 канона): рецидив после сверла на потолке силы — причина не в контексте (недостижимая
    цель, неоднозначный тул, битый вход). Сверлить дальше бессмысленно: агенту — предложение сменить подход (другой
    способ, спросить, честно завершить с тем, что есть), оператору — WARNING `loop_guard.situational_loop`."""
    name = 'suggest_pivot'
    badge = 'pill'

    async def apply(self, cure, step):
        cure.ctx.kernel_notify_atomic(SEVERITY_WARNING, 'loop_guard.situational_loop',
                                      f'агент {cure.agent_id.value}: рецидив после сверла на потолке силы — причина не '
                                      f'в контексте (инцидент {cure.number}, детектор {cure.verdict.detector})')
        index, text = texts.choose('pivot', cure.used_before + tuple(cure.used))
        cure.used.append(index)
        put(cure, text)
