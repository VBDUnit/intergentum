# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тела актов генерации (арх §8.1; ТЗ 2.2 §2.6): тройка `inference.generation.begin/next/finish` и
`inference.models.list`. Тело видит только аргументы, карантин и внешний мир (навык `acts` §8): конфигурация
провайдера приезжает аргументами `begin` (вердикт И4). Сейчас — семейство `DUMMY` (без сети); `OPENAI_CHAT` —
второй половиной захода поверх транспорта `acts/http_sse/`.

`begin` кладёт поток в карантин и отдаёт талон; `next` — одна порция событий и признак конца; `finish` закрывает и
гасит талон (`abort` — «достаточно» провайдеру)."""
import asyncio
import collections
import random

from kernel.acts.errors import ActRefusedValueError
from modules.inference.providers.families import dummy
from modules.inference.providers.families.base import FAMILY_DUMMY

#: Слов в порции дамми, если опции не сказали иначе (настройка `[generation].chunk_tokens`).
DEFAULT_CHUNK_WORDS = 9


async def begin(family, dialect, base_url, model, request, options, token, *, quarantine):
    if family != FAMILY_DUMMY:
        raise ActRefusedValueError(f'inference.generation.begin: семейство «{family}» ещё не поддержано')
    rng = random.Random()
    portions = dummy.plan(request, dict(options.get('extra') or {}), rng,
                          int(options.get('chunk_tokens') or DEFAULT_CHUNK_WORDS))
    stream = {'portions': collections.deque(portions), 'delay': float((options.get('extra') or {})
                                                                      .get('portion_delay_sec', 0) or 0)}
    return quarantine.issue_talon(stream)


async def next_portion(talon, *, quarantine):
    stream = quarantine.by_talon(talon)
    if stream['delay']:
        await asyncio.sleep(stream['delay'])
    if not stream['portions']:
        return {'events': [], 'done': True}
    events = stream['portions'].popleft()
    for event in events:
        if event.get('kind') == 'fail':
            raise _failure(event.get('reason'))
    return {'events': events, 'done': not stream['portions']}


def _failure(reason):
    """Обрыв дамми — тем же исключением, каким его даст сеть."""
    if reason == 'refused':
        return ConnectionRefusedError('dummy: соединение отказано')
    return ConnectionResetError('dummy: соединение сброшено')


async def finish(talon, mode, *, quarantine):
    quarantine.revoke_talon(talon)
    return None


async def models_list(family, dialect, base_url, token):
    if family != FAMILY_DUMMY:
        raise ActRefusedValueError(f'inference.models.list: семейство «{family}» ещё не поддержано')
    return ['dummy-model']
