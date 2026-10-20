# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тела актов генерации (арх §8.1; ТЗ 2.2 §2.6): тройка `inference.generation.begin/next/finish` и
`inference.models.list`. Тело видит только аргументы, карантин и внешний мир (навык `acts` §8): конфигурация
провайдера приезжает аргументами `begin` (вердикт И4). Семейства: `DUMMY` — без сети; `OPENAI_CHAT` — поверх транспорта
`acts/http_sse/` (блокирующие шаги — в пуле потоков слоя, ожидание с дедлайном), разбор потока — парсер семейства.

`begin` кладёт поток в карантин и отдаёт талон; `next` — одна порция событий и признак конца; `finish` закрывает и
гасит талон (`abort` — «достаточно» провайдеру: закрытие будит поток, который ждёт чтения)."""
import asyncio
import collections
import random
import time

from kernel.acts.errors import ActRefusedValueError
from modules.inference.acts.http_sse import transport
from modules.inference.providers.families import dummy, openai_chat
from modules.inference.providers.errors import ProviderHTTPError, StreamBodyError
from modules.inference.providers.families.base import FAMILY_DUMMY, FAMILY_OPENAI_CHAT
from sync.base import deadline_sanity
from sync.threads import run_blocking, run_blocking_acquire

#: Слов в порции дамми, если опции не сказали иначе (настройка `[generation].chunk_tokens`).
DEFAULT_CHUNK_WORDS = 9


#: Секунды сверх сроков сокета на шаг в пуле: дедлайн ожидания — не раньше, чем сработал бы сам сокет.
STEP_MARGIN = 9
#: Сроки по умолчанию, если опции не сказали иначе (настройки `[generation].connect_timeout_sec` / `read_timeout_sec`).
DEFAULT_CONNECT = 19
DEFAULT_READ = 95


def _step_sanity(seconds):
    """Дедлайн блокирующего шага в пуле по часам ОС: срок внешней среды, нашей паузе мира не подчинён."""
    return deadline_sanity(seconds + STEP_MARGIN, time.monotonic)


def _proxy(options):
    """Прокси провайдера (`extra.proxy`); нет — транспорт возьмёт окружение процесса."""
    return (options.get('extra') or {}).get('proxy') or None


def _timeouts(options):
    return (float(options.get('connect_timeout') or DEFAULT_CONNECT), float(options.get('read_timeout') or DEFAULT_READ))


async def begin(family, dialect, base_url, model, request, options, token, *, quarantine):
    if family == FAMILY_OPENAI_CHAT:
        return await _openai_begin(base_url, request, options, token, quarantine)
    if family != FAMILY_DUMMY:
        raise ActRefusedValueError(f'inference.generation.begin: семейство «{family}» ещё не поддержано')
    rng = random.Random()
    portions = dummy.plan(request, dict(options.get('extra') or {}), rng,
                          int(options.get('chunk_tokens') or DEFAULT_CHUNK_WORDS))
    stream = {'portions': collections.deque(portions), 'attempt': int(options.get('attempt') or 0),
              'delay': float((options.get('extra') or {}).get('portion_delay_sec', 0) or 0)}
    return quarantine.issue_talon(stream)


async def _openai_begin(base_url, request, options, token, quarantine):
    """Открыть запрос Chat Completions: код ошибки — `ProviderHTTPError` с началом тела, поток — в карантин."""
    connect, read = _timeouts(options)
    streaming = bool(options.get('streaming', True))
    headers = {'Content-Type': 'application/json', 'Accept': 'text/event-stream' if streaming else 'application/json'}
    headers.update({str(name): str(value) for name, value in (options.get('headers') or {}).items()})
    if token:
        headers['Authorization'] = f'Bearer {token}'
    opened = await run_blocking_acquire(transport.open_response, 'POST', base_url.rstrip('/') + '/chat/completions',
                                        headers, request.encode('utf-8'), connect, read, _proxy(options),
                                        release=transport.close_quietly, sanity=_step_sanity(connect + read),
                                        release_sanity=_step_sanity(connect + read))
    if opened.status >= 400:
        body = await run_blocking(transport.error_body, opened, sanity=_step_sanity(read))
        opened.close()
        raise ProviderHTTPError(opened.status, body)
    parser = openai_chat.StreamParser(options.get('parser')) if streaming else None
    stream = {'family': FAMILY_OPENAI_CHAT, 'opened': opened, 'parser': parser, 'read': read,
              'chunk': int(options.get('chunk_tokens') or DEFAULT_CHUNK_WORDS)}
    return quarantine.issue_talon(stream)


def _openai_portion(stream):
    """Шаг в пуле: события до `chunk` текстовых дельт и вызовов либо до конца потока. Однократный ответ — целиком."""
    opened = stream['opened']
    parser = stream['parser']
    if parser is None:
        return {'events': openai_chat.parse_whole(opened.read_all().decode('utf-8', errors='replace')), 'done': True}
    events = []
    counted = 0
    while counted < stream['chunk']:
        line = opened.read_line()
        if line is None:
            return {'events': events + parser.close(), 'done': True}
        fresh = parser.feed(line)
        events.extend(fresh)
        counted += sum(1 for event in fresh if event['kind'] != 'finish')
        if parser.done:
            return {'events': events + parser.close(), 'done': True}
    return {'events': events, 'done': False}


async def next_portion(talon, *, quarantine):
    stream = quarantine.by_talon(talon)
    if stream.get('family') == FAMILY_OPENAI_CHAT:
        return await run_blocking(_openai_portion, stream, sanity=_step_sanity(stream['read']))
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
    stream = quarantine.revoke_talon(talon)
    if stream.get('family') == FAMILY_OPENAI_CHAT:
        stream['opened'].close()                      # и «дочитан», и «достаточно» — соединение закрывается сразу
    return None


#: Диалект, у которого есть список с состоянием загрузки (LM Studio `/api/v0/models`): загруженная модель — первой.
LOADED_STATE_DIALECT = 'lmstudio'


async def models_list(family, dialect, base_url, options, token):
    """Имена моделей поставщика; дамми отвечает списком `models` из `extra` провайдера (по умолчанию — одна модель).
    `OPENAI_CHAT` — `GET /models`; у LM Studio сначала `/api/v0/models` (загруженные первыми), не отвечает — общий."""
    if family == FAMILY_DUMMY:
        extra = options.get('extra') or {}
        if extra.get('models_refused'):
            raise ConnectionRefusedError('dummy: опрос моделей — соединение отказано')
        return list(extra.get('models') or ['dummy-model'])
    if family != FAMILY_OPENAI_CHAT:
        raise ActRefusedValueError(f'inference.models.list: семейство «{family}» ещё не поддержано')
    headers = {'Accept': 'application/json'}
    if token:
        headers['Authorization'] = f'Bearer {token}'
    root = base_url.rstrip('/')
    if dialect == LOADED_STATE_DIALECT and root.endswith('/v1'):
        try:
            text = await _get_text(root[:-len('/v1')] + '/api/v0/models', headers, options)
            return openai_chat.parse_models(text, loaded_first=True)
        except (ProviderHTTPError, ValueError):
            pass                                        # старый LM Studio без /api/v0 — общий список
    return openai_chat.parse_models(await _get_text(root + '/models', headers, options))


async def _get_text(url, headers, options):
    connect, read = _timeouts(options)
    opened = await run_blocking_acquire(transport.open_response, 'GET', url, headers, b'', connect, read,
                                        _proxy(options),
                                        release=transport.close_quietly, sanity=_step_sanity(connect + read),
                                        release_sanity=_step_sanity(connect + read))
    try:
        if opened.status >= 400:
            raise ProviderHTTPError(opened.status, await run_blocking(transport.error_body, opened,
                                                                      sanity=_step_sanity(read)))
        body = await run_blocking(opened.read_all, sanity=_step_sanity(read))
    finally:
        opened.close()
    return body.decode('utf-8', errors='replace')
