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
from modules.loop_guard import texts
from modules.loop_guard.treatments.base import Treatment

AUTHOR_OVERRIDE_KEY = 'inference.author_override'
AUTHOR_OVERRIDE_USER = 'user'
FROM_KEY = 'inference.from'
NO_FORWARD_KEY = 'no_forward'
INCIDENT_KEY = 'loop_guard.incident'


class FillTextShort(Treatment):
    name = 'fill_text_s'
    badge = 'pill'

    async def apply(self, cure, step):
        index, text = texts.choose('heal_short', cure.used_before + tuple(cure.used))
        cure.used.append(index)
        message = Message((TextChunk(text),))
        message.meta.set(AREA_GLOBAL, AUTHOR_OVERRIDE_KEY, AUTHOR_OVERRIDE_USER)
        message.meta.set(AREA_GLOBAL, FROM_KEY, texts.first('from'))
        message.meta.set(AREA_GLOBAL, NO_FORWARD_KEY, True)
        message.meta.set(AREA_SEMILOCAL, INCIDENT_KEY, cure.number)
        cure.ctx.kernel_add_message_atomic(cure.agent_id, message)
