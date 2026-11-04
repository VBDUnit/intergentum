# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Источник порций генерации (арх §6.2 шаг 3, §8.3; канон v26.178): у сетевых семейств и дамми — тройка актов
`inference.generation.begin/next/finish` (внешний мир), у семейства без внешнего мира (`driver = internal`, сценарный
провайдер) — внутренний генератор модуля с тем же видом событий. Всё прочее в задаче генерации — общее: сообщение
ответа, порции, финал, обрыв, М-5, моменты замера; различие — только кто отдаёт порции.

Вид порции — как у тела акта `next`: `{'events': [...], 'done': bool}`."""
import collections

from modules.inference.pipeline import scenario
from modules.inference.providers.families.family import DRIVER_INTERNAL

BEGIN = 'inference.generation.begin'
NEXT = 'inference.generation.next'
FINISH = 'inference.generation.finish'


class ActSource:
    """Тройка актов генерации: талон потока — в карантине модуля у тела акта."""

    def __init__(self, ctx):
        self.ctx = ctx

    async def begin(self, provider, model, request, options, token):
        return (await self.ctx.kernel_get_act_atomic(BEGIN).run_async(provider.family, provider.dialect,
                                                                     provider.base_url, model, request, options,
                                                                     token)).value

    async def next(self, talon):
        return (await self.ctx.kernel_get_act_atomic(NEXT).run_async(talon)).value

    async def finish(self, talon, mode):
        await self.ctx.kernel_get_act_atomic(FINISH).run_async(talon, mode)


class InternalSource:
    """Семейство без внешнего мира: реплика целиком готовится в `begin` (сценарий — скрипт TyphonLight), дальше
    порции отдаются из очереди. Поток — объект этой попытки генерации, не карантин: внешнего мира здесь нет."""

    def __init__(self, ctx, family, agent_id):
        self.ctx = ctx
        self.family = family
        self.agent_id = agent_id

    async def begin(self, provider, model, request, options, token):
        reply = await scenario.reply_async(self.ctx, self.agent_id, provider, self.family.text_of(request))
        return collections.deque(self.family.portions(reply, request, int(options['chunk_tokens'])))

    async def next(self, stream):
        if not stream:
            return {'events': [], 'done': True}
        events = stream.popleft()
        return {'events': events, 'done': not stream}

    async def finish(self, stream, mode):
        stream.clear()


def source_of(ctx, family, agent_id):
    """Источник порций для семейства."""
    if family.driver == DRIVER_INTERNAL:
        return InternalSource(ctx, family, agent_id)
    return ActSource(ctx)
