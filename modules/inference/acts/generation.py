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
from modules.inference.providers.errors import ProviderHTTPError, StreamBodyError
from modules.inference.providers.families.base import FAMILY_DUMMY

#: Слов в порции дамми, если опции не сказали иначе (настройка `[generation].chunk_tokens`).
DEFAULT_CHUNK_WORDS = 9


async def begin(family, dialect, base_url, model, request, options, token, *, quarantine):
    if family != FAMILY_DUMMY:
        raise ActRefusedValueError(f'inference.generation.begin: семейство «{family}» ещё не поддержано')
    rng = random.Random()
    portions = dummy.plan(request, dict(options.get('extra') or {}), rng,
                          int(options.get('chunk_tokens') or DEFAULT_CHUNK_WORDS))
    stream = {'portions': collections.deque(portions), 'attempt': int(options.get('attempt') or 0),
              'delay': float((options.get('extra') or {}).get('portion_delay_sec', 0) or 0)}
    return quarantine.issue_talon(stream)


async def next_portion(talon, *, quarantine):
    stream = quarantine.by_talon(talon)
    if stream['delay']:
        await asyncio.sleep(stream['delay'])
    if not stream['portions']:
        return {'events': [], 'done': True}
    events = stream['portions'].popleft()
    for event in events:
        active = event.get('attempts') is None or stream['attempt'] < event['attempts']
        if event.get('kind') == 'fail' and active:
            raise _failure(event.get('reason'))
        if event.get('kind') == 'stall' and active:
            await asyncio.sleep(event['seconds'])
    events = [event for event in events if event.get('kind') not in ('fail', 'stall')]
    return {'events': events, 'done': not stream['portions']}


#: Тело ответа дамми, похожее на ошибку рендера шаблона движка (LM Studio: `Jinja Exception`).
TEMPLATE_BODY = 'Error rendering prompt with jinja template: Jinja Exception: roles must alternate'


def _failure(reason):
    """Обрыв дамми — тем же исключением, каким его даст сеть или сервер."""
    if reason == 'refused':
        return ConnectionRefusedError('dummy: соединение отказано')
    if reason == 'stream_error':
        return StreamBodyError('{"error": {"message": "dummy: model crashed"}}')
    if isinstance(reason, str) and reason.startswith('http_'):
        code, _, kind = reason[len('http_'):].partition('_')
        return ProviderHTTPError(int(code), TEMPLATE_BODY if kind == 'template' else f'dummy: HTTP {code}')
    return ConnectionResetError('dummy: соединение сброшено')


async def finish(talon, mode, *, quarantine):
    quarantine.revoke_talon(talon)
    return None


async def models_list(family, dialect, base_url, options, token):
    """Имена моделей поставщика; дамми отвечает списком `models` из `extra` провайдера (по умолчанию — одна модель)."""
    if family != FAMILY_DUMMY:
        raise ActRefusedValueError(f'inference.models.list: семейство «{family}» ещё не поддержано')
    return list((options.get('extra') or {}).get('models') or ['dummy-model'])
