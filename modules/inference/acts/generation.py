# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тела актов генерации (арх §8.1; ТЗ 2.2 §2.6): тройка `inference.generation.begin/next/finish` и
`inference.models.list`. Тело видит только аргументы, карантин и внешний мир (навык `acts` §8): конфигурация
провайдера приезжает аргументами `begin` (вердикт И4). Семейство — по имени из реестра (`families/base.py`; ТЗ 2.2д
§1); его `driver` выбирает путь: `local` — без сети (дамми), `http` — общий сетевой путь поверх транспорта
`acts/transport.py` на копии либы `httpwire` (блокирующие шаги — в пуле потоков слоя, ожидание с дедлайном): адрес,
заголовки и разбор потока — методы семейства.

`begin` кладёт поток в карантин и отдаёт талон; `next` — одна порция событий и признак конца; `finish` гасит талон и
отпускает соединение (`completed` — дочитанный ответ возвращает его в пул модуля; `abort` — «достаточно» провайдеру:
закрытие будит поток, который ждёт чтения). Приватный `inference.transport.release` закрывает пул при выгрузке."""
import asyncio
import collections
import dataclasses
import random
import time
import urllib.parse

from kernel.acts.errors import ActRefusedValueError
from modules.inference.acts import transport
from modules.inference.providers.errors import ProviderConfigurationError, ProviderHTTPError, StreamBodyError
from modules.inference.providers.families import base as families
from modules.inference.providers.families import catalogs
from modules.inference.providers.families.family import DRIVER_HTTP, DRIVER_INTERNAL, DRIVER_LOCAL, READ_BYTES
from sync.base import deadline_sanity
from sync.threads import run_blocking, run_blocking_acquire

#: Числа тела приезжают опциями `begin` и `models.list` (навык `acts` §3 п.1: настроек тело не читает): сроки и порция
#: — `[generation]`, потолки и запас шага — `[transport]` (`TransportSettings.options`).
TRANSPORT_KEYS = ('step_margin', 'max_body', 'error_body')


def _positive(options, key, where):
    value = options.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ActRefusedValueError(f'{where}: опция «{key}» — число > 0 из настроек модуля, получено {value!r}')
    return value


def _numbers(options, where):
    """Сроки и потолки из опций → словарь; чего нет — отказ акта (своих чисел у тела нет)."""
    numbers = {'connect': float(_positive(options, 'connect_timeout', where)),
               'read': float(_positive(options, 'read_timeout', where))}
    transport_options = options.get('transport')
    if not isinstance(transport_options, dict):
        raise ActRefusedValueError(f'{where}: опция «transport» — словарь {TRANSPORT_KEYS}, получено '
                                   f'{transport_options!r}')
    for key in TRANSPORT_KEYS:
        numbers[key] = _positive(transport_options, key, where)
    return numbers


def _step_sanity(seconds, numbers):
    """Дедлайн блокирующего шага в пуле по часам ОС: срок внешней среды, нашей паузе мира не подчинён; запас сверх
    сроков сокета — чтобы сначала сработал сам сокет."""
    return deadline_sanity(seconds + numbers['step_margin'], time.monotonic)


def _proxy(options):
    """Прокси провайдера (`extra.proxy`); нет — транспорт возьмёт окружение процесса."""
    return (options.get('extra') or {}).get('proxy') or None


def _origin(url):
    parts = urllib.parse.urlsplit(url)
    return parts.scheme, parts.hostname, parts.port or transport.SCHEMES.get(parts.scheme)


def _with_extra_headers(headers, options, base_url, url):
    """Дополнительные заголовки подключения следуют только на его сервер."""
    extra = options.get('headers', (options.get('extra') or {}).get('headers')) or {}
    if not extra or _origin(base_url) != _origin(url):
        return headers
    if not isinstance(extra, dict):
        raise ProviderConfigurationError('extra.headers: ожидается таблица заголовков')
    reserved = {'host', 'authorization', 'proxy-authorization', 'api-key', 'x-api-key', 'x-goog-api-key',
                'content-length', 'transfer-encoding', 'connection'}
    reserved.update(name.lower() for name in headers)
    for name, value in extra.items():
        key = name.lower()
        if key in reserved or key.startswith('x-amz-'):
            raise ProviderConfigurationError(f'extra.headers: заголовок «{name}» уже задан или служебный')
        headers[name] = str(value)
        reserved.add(key)
    return headers


def _family(name, where):
    """Семейство по имени из аргументов; такого нет — отказ акта."""
    found = families.family_of(name)
    if found is None:
        raise ActRefusedValueError(f'{where}: семейство «{name}» ещё не поддержано')
    return found


async def begin(family, dialect, base_url, model, request, options, token, *, quarantine):
    family = _family(family, 'inference.generation.begin')
    if family.driver == DRIVER_INTERNAL:
        raise ActRefusedValueError(f'inference.generation.begin: семейство «{family.name}» наружу не ходит — порции '
                                   f'отдаёт модуль, актом генерации оно не исполняется (арх §8.3)')
    if family.driver == DRIVER_HTTP:
        return await _http_begin(family, base_url, model, request, options, token, quarantine)
    if (options.get('extra') or {}).get('reject_tools') and request.get('tools'):
        raise ProviderHTTPError(400, 'dummy: this server does not accept the tools field')   # как сервер без шаблона тулов
    rng = random.Random()
    portions = family.plan(request, dict(options.get('extra') or {}), rng,
                           int(_positive(options, 'chunk_tokens', 'inference.generation.begin')))
    stream = {'driver': DRIVER_LOCAL, 'portions': collections.deque(portions), 'attempt': int(options.get('attempt') or 0),
              'delay': float((options.get('extra') or {}).get('portion_delay_sec', 0) or 0)}
    await _connect_stall(stream)
    return quarantine.issue_talon(stream)


async def _connect_stall(stream):
    """Дамми: подключение длится, пока не пройдут ведущие порции `connect_stall` (активные на этой попытке)."""
    while stream['portions'] and stream['portions'][0] and stream['portions'][0][0].get('kind') == 'connect_stall':
        event = stream['portions'].popleft()[0]
        if event.get('attempts') is None or stream['attempt'] < event['attempts']:
            await asyncio.sleep(event['seconds'])


async def _http_begin(family, base_url, model, request, options, token, quarantine):
    """Открыть запрос семейства по сети: код ошибки — `ProviderHTTPError` с началом тела, поток — в карантин."""
    numbers = _numbers(options, 'inference.generation.begin')
    chunk = int(_positive(options, 'chunk_tokens', 'inference.generation.begin'))
    connect, read = numbers['connect'], numbers['read']
    streaming = bool(options.get('streaming', True))
    wire = dict(options.get('wire') or {})
    url = family.chat_url(base_url, model, streaming)
    headers = family.request_headers(streaming, token, wire, url=url, body=request, now=time.time())
    headers = _with_extra_headers(headers, options, base_url, url)
    opened = await run_blocking_acquire(transport.open_response, 'POST', url,
                                        headers, request.encode('utf-8'), connect, read, _proxy(options),
                                        transport.pool_of(quarantine), release=transport.close_quietly,
                                        sanity=_step_sanity(connect + read, numbers),
                                        release_sanity=_step_sanity(connect + read, numbers))
    if opened.status >= 400:
        body = await run_blocking(transport.error_body, opened, numbers['error_body'],
                                  sanity=_step_sanity(read, numbers))
        opened.close()
        raise ProviderHTTPError(opened.status, body)
    parser = family.parser(wire) if streaming else None
    stream = {'driver': DRIVER_HTTP, 'family': family, 'opened': opened, 'parser': parser, 'numbers': numbers,
              'chunk': chunk}
    return quarantine.issue_talon(stream)


def _http_portion(stream):
    """Шаг в пуле: события до `chunk` текстовых дельт и вызовов либо до конца потока. Однократный ответ — целиком."""
    opened = stream['opened']
    parser = stream['parser']
    if parser is None:
        body = opened.read_all(stream['numbers']['max_body'])
        return {'events': stream['family'].parse_whole(body.decode('utf-8', errors='replace')), 'done': True}
    events = []
    counted = 0
    by_bytes = stream['family'].reading == READ_BYTES
    while counted < stream['chunk']:
        if by_bytes:
            piece = opened.read_piece() or None             # пустые байты — тело кончилось
        else:
            piece = opened.read_line(stream['numbers']['max_body'])   # пустая строка — граница события SSE
        if piece is None:
            return _parsed_portion(parser, events + parser.close(), True)
        fresh = parser.feed(piece)
        events.extend(fresh)
        counted += sum(1 for event in fresh if event['kind'] != 'finish')
        if parser.done:
            return _parsed_portion(parser, events + parser.close(), True)
    return _parsed_portion(parser, events, False)


def _parsed_portion(parser, events, done):
    portion = {'events': events, 'done': done}
    reported = getattr(parser, 'reported_model', None)
    if isinstance(reported, str) and reported:
        portion['reported_model'] = reported
    return portion


async def next_portion(talon, *, quarantine):
    stream = quarantine.by_talon(talon)
    if stream['driver'] == DRIVER_HTTP:
        numbers = stream['numbers']
        return await run_blocking(_http_portion, stream, sanity=_step_sanity(numbers['read'], numbers))
    if stream['delay']:
        await asyncio.sleep(stream['delay'])
    if not stream['portions']:
        return {'events': [], 'done': True}
    events = stream['portions'].popleft()
    for event in events:
        active = event.get('attempts') is None or stream['attempt'] < event['attempts']
        if event.get('kind') == 'fail' and active:
            raise _failure(event.get('reason'), event.get('body'))
        if event.get('kind') == 'stall' and active:
            await asyncio.sleep(event['seconds'])
    events = [event for event in events if event.get('kind') not in ('fail', 'stall')]
    return {'events': events, 'done': not stream['portions']}


#: Тело ответа дамми, похожее на ошибку рендера шаблона движка (LM Studio: `Jinja Exception`).
TEMPLATE_BODY = 'Error rendering prompt with jinja template: Jinja Exception: roles must alternate'


def _failure(reason, body=None):
    """Обрыв дамми — тем же исключением, каким его даст сеть или сервер; `body` — тело события ошибки в потоке."""
    if reason == 'refused':
        return ConnectionRefusedError('dummy: соединение отказано')
    if reason == 'stream_error':
        return StreamBodyError(body or '{"error": {"message": "dummy: model crashed"}}')
    if isinstance(reason, str) and reason.startswith('http_'):
        code, _, kind = reason[len('http_'):].partition('_')
        return ProviderHTTPError(int(code), TEMPLATE_BODY if kind == 'template' else f'dummy: HTTP {code}')
    return ConnectionResetError('dummy: соединение сброшено')


async def finish(talon, mode, *, quarantine):
    stream = quarantine.revoke_talon(talon)
    if stream['driver'] == DRIVER_HTTP:
        if mode == 'completed':
            stream['opened'].release(transport.pool_of(quarantine))   # дочитан — в пул, иначе закрыть
        else:
            stream['opened'].close()                  # «достаточно» — соединение закрывается сразу
    return None


async def transport_release(*, quarantine):
    """Закрыть простаивающие соединения пула (выгрузка модуля) → сколько закрыто."""
    return transport.pool_of(quarantine).clear()


async def models_list(family, dialect, base_url, options, token, *, quarantine):
    """Опрос каталога. Подробный результат несёт признаки полноты и подтверждённой загрузки."""
    family = _family(family, 'inference.models.list')
    if family.driver in (DRIVER_LOCAL, DRIVER_INTERNAL):
        extra = options.get('extra') or {}
        if extra.get('models_refused'):
            raise ConnectionRefusedError('dummy: опрос моделей — соединение отказано')
        return _catalogue(options, family.models(extra))

    wire = dict(options.get('wire') or {})
    try:
        sources = catalogs.sources_of(options.get('sources'))
        running = catalogs.running_source_of(options.get('running_source'))
    except ValueError as error:
        raise ActRefusedValueError(f'inference.models.list: {error}') from None

    async def read(source):
        url = source.url(base_url)
        headers = family.catalog_headers(token, wire, url=url, now=time.time())
        headers = _with_extra_headers(headers, options, base_url, url)
        text, response_headers = await _catalogue_response(url, headers, options, quarantine)
        return source.read(text, response_headers)

    snapshot = None
    error = None
    for source in sources:
        try:
            facts, complete = await read(source)
        except (OSError, ValueError) as failed:
            if running is None and isinstance(failed, OSError) and not isinstance(failed, ProviderHTTPError):
                raise
            error = failed
            continue
        loaded_known = source.reports_loaded and complete and all(item.loaded is not None for item in facts)
        if snapshot is None or loaded_known:
            snapshot = facts, complete, loaded_known
        if loaded_known or not source.reports_loaded:
            break
    if snapshot is None and running is None:
        if isinstance(error, ValueError):
            raise OSError('поставщик вернул неверный формат списка моделей') from error
        raise error
    facts, complete, loaded_known = snapshot or ([], False, False)
    if running is not None:
        try:
            active, loaded_known = await read(running)
        except (OSError, ValueError) as failed:
            if snapshot is None:
                raise OSError('поставщик не вернул каталог или список запущенных моделей') from failed
            loaded_known = False                       # каталог годится, состояние загрузки неизвестно
        else:
            by_name = {}
            known_names = {item.name for item in active}
            for item in active:
                detail = await _running_model_details(running, item, family, base_url, wire, token, options, quarantine)
                if detail is not None:
                    by_name[detail.name] = detail
            facts = [by_name.pop(item.name, dataclasses.replace(item, loaded=False)) for item in facts
                     if item.name not in known_names or item.name in by_name]
            facts.extend(by_name.values())
    return _catalogue(options, facts, complete=complete, loaded_known=loaded_known)


async def _running_model_details(source, model, family, base_url, wire, token, options, quarantine):
    url, body = source.detail_request(base_url, model)
    headers = family.catalog_headers(token, wire, url=url, now=time.time())
    headers['Content-Type'] = 'application/json'
    headers = _with_extra_headers(headers, options, base_url, url)
    try:
        text, _ = await _catalogue_response(url, headers, options, quarantine, body=body)
        return source.details(model, text)
    except (OSError, ValueError):
        return model                                # загрузка подтверждена, возможности неизвестны


def _catalogue(options, facts, *, complete=True, loaded_known=False):
    listed = [item.as_value() for item in facts]
    if options.get('catalogue'):
        return {'models': listed, 'complete': complete, 'loaded_known': loaded_known}
    return listed


async def _catalogue_response(url, headers, options, quarantine, *, body=None):
    numbers = _numbers(options, 'inference.models.list')
    connect, read = numbers['connect'], numbers['read']
    pool = transport.pool_of(quarantine)
    opened = await run_blocking_acquire(transport.open_response, 'GET' if body is None else 'POST', url,
                                        headers, body or b'', connect, read, _proxy(options), pool,
                                        release=transport.close_quietly, sanity=_step_sanity(connect + read, numbers),
                                        release_sanity=_step_sanity(connect + read, numbers))
    try:
        if opened.status >= 400:
            raise ProviderHTTPError(opened.status, await run_blocking(transport.error_body, opened,
                                                                      numbers['error_body'],
                                                                      sanity=_step_sanity(read, numbers)))
        body = await run_blocking(opened.read_all, numbers['max_body'], sanity=_step_sanity(read, numbers))
    except BaseException:
        opened.close()
        raise
    opened.release(pool)                              # дочитан — соединение в пул модуля
    return body.decode('utf-8', errors='replace'), opened.headers
