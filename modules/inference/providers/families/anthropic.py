# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Семейство `ANTHROPIC` — Messages API (арх инференса §3, §7.2, §8.2; ТЗ семейств, этап Э1). JSON здесь — чужой
протокол (граница линтера `modules/inference/providers/`).

Сериализатор: `system` — полем (блоками текста), тулы — `input_schema`; пара вызов ↔ результат — блоки `tool_use` в
реплике ассистента и `tool_result` (с `is_error`) в реплике пользователя; подряд идущие результаты тулов и реплики
пользователя — один ход пользователя, результаты первыми (протокол: результаты сразу за вызовами). Ответ тула несёт
вложения (`tool_result_attachments = True`): части `text` и `image`. Рассуждение прошлой реплики — блок `thinking` с
подписью первым; без подписи не шлётся (Anthropic проверяет подпись, чужое рассуждение отвергнет). `max_tokens`
протокол требует всегда (`requires_max_tokens`): нет предела в регулировке — сборка берёт предел ответа карточки.

Кеш (§7.2): брейкпоинты `cache_control` ставит сериализатор — после тулов, после system и скользящий на последнем блоке
последней реплики (протокол позволяет четыре; трёх хватает: прошлые ходы находятся по префиксу). Байты префикса от хода
к ходу не меняются: брейкпоинт стоит только на последнем блоке, который следующий ход сдвигает вперёд.

Разборщик потока: SSE с именованными событиями `message_start` → (`content_block_start` → `content_block_delta`* →
`content_block_stop`)* → `message_delta` → `message_stop`; `ping` и неизвестные события — пропуск; `error` —
терминальная ошибка потока. Дельты: `text_delta` → текст, `thinking_delta` → рассуждения, `signature_delta` →
подпись, `input_json_delta` → аргументы вызова (вызов уходит собранным по `content_block_stop`). Usage: вход — из
`message_start`, выход — из `message_delta` (кумулятивно — последнее значение, не сумма). Строки паспорта — в смысле
общем для семейств: `input` — весь вход вместе с кешем (у Anthropic `input_tokens` кеша не включает),
`cached_read` — чтение кеша, `cache_write_5m` / `cache_write_1h` — запись кеша."""
import base64
import json

from modules.inference.providers.errors import StreamBodyError
from modules.inference.providers.families import family
from modules.inference.providers.families.openai_chat import FIELD_CONTENT, FIELD_THINKING, call_event

API_VERSION = '2023-06-01'
IMAGE_TYPES = frozenset(('image/png', 'image/jpeg', 'image/gif', 'image/webp'))
EPHEMERAL = {'type': 'ephemeral'}
ROLE_TOOL = 'tool'
#: Значения `tool_choice_mode` диалекта, которые Anthropic понимает (`{"type": …}`).
TOOL_CHOICES = frozenset(('auto', 'any', 'none'))


def _dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _parts(content):
    """Содержимое → блоки `text` / `image`; пустая строка — без блоков."""
    if isinstance(content, str):
        return [{'type': 'text', 'text': content}] if content else []
    out = []
    for part in content:
        if part['type'] == 'text':
            if part['text']:
                out.append({'type': 'text', 'text': part['text']})
        else:
            out.append({'type': 'image', 'source': {'type': 'base64', 'media_type': part['media_type'],
                                                    'data': base64.b64encode(part['data']).decode('ascii')}})
    return out


def _assistant(item):
    blocks = []
    if item.get('reasoning') and item.get('reasoning_signature'):
        blocks.append({'type': 'thinking', 'thinking': item['reasoning'], 'signature': item['reasoning_signature']})
    blocks.extend(_parts(item.get('content', '')))
    for call in item.get('tool_calls') or ():
        blocks.append({'type': 'tool_use', 'id': call['id'], 'name': call['name'], 'input': call.get('arguments') or {}})
    return blocks


def _tool_result(item):
    block = {'type': 'tool_result', 'tool_use_id': item['tool_call_id'], 'content': _parts(item.get('content', ''))}
    if item.get('is_error'):
        block['is_error'] = True
    return block


def _messages(items):
    """Реплики сборки → ходы Anthropic: подряд идущие результаты тулов и реплики пользователя — один ход."""
    out = []
    for item in items:
        role = item['role']
        if role == 'assistant':
            out.append({'role': 'assistant', 'content': _assistant(item)})
            continue
        if role == ROLE_TOOL:
            blocks = [_tool_result(item)]
        elif role == 'user':
            blocks = _parts(item.get('content', ''))
        else:
            raise TypeError(f'реплика роли «{role}» — Anthropic принимает system только полем (сборка переводит '
                            f'system посреди ленты по mid_system диалекта)')
        if out and out[-1]['role'] == 'user':
            out[-1]['content'].extend(blocks)
        else:
            out.append({'role': 'user', 'content': blocks})
    return out


def _mark_last(blocks):
    if blocks:
        blocks[-1]['cache_control'] = dict(EPHEMERAL)


def serialize(request, quirks):
    """Нейтральный запрос сборщика → тело запроса Messages API (строка JSON)."""
    body = {'model': request['model'], 'max_tokens': request['max_tokens'],
            'stream': bool(request.get('stream', True))}
    if request.get('system'):
        body['system'] = [{'type': 'text', 'text': request['system']}]
        _mark_last(body['system'])
    if request.get('tools'):
        body['tools'] = [{'name': tool['name'], 'description': tool['description'],
                          'input_schema': tool['parameters']} for tool in request['tools']]
        _mark_last(body['tools'])
    if quirks.tool_choice_mode in TOOL_CHOICES and request.get('tools'):
        body['tool_choice'] = {'type': quirks.tool_choice_mode}
    messages = _messages(request.get('messages', ()))
    if messages:
        _mark_last(messages[-1]['content'])
    body['messages'] = messages
    for name, value in (request.get('sampling') or {}).items():
        body[name] = value
    return _dumps(body)


def usage_rows(usage, rows=None):
    """Строки паспорта из usage Anthropic поверх уже собранных (`message_delta` дописывает выход к `message_start`)."""
    rows = dict(rows or {})

    def number(key):
        value = usage.get(key)
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    fresh, read, written = number('input_tokens'), number('cache_read_input_tokens'), number(
        'cache_creation_input_tokens')
    if fresh is not None:
        rows['input'] = fresh + (read or 0) + (written or 0)
    if read:
        rows['cached_read'] = read
    split = usage.get('cache_creation') if isinstance(usage.get('cache_creation'), dict) else {}
    hour = split.get('ephemeral_1h_input_tokens')
    if isinstance(hour, int) and hour:
        rows['cache_write_1h'] = hour
        written = (written or 0) - hour
    if written:
        rows['cache_write_5m'] = written
    output = number('output_tokens')
    if output is not None:
        rows['output'] = output
    return rows


class StreamParser:
    """Разбор потока SSE построчно: `feed(строка)` → события; `done` — пришёл `message_stop`; `close()` — конец."""

    def __init__(self, wire):
        self._data = []
        self._blocks = {}               # индекс → [тип, id, имя, аргументы-текст]
        self.reported_model = None
        self._finish = None
        self._usage = {}
        self.done = False
        self._closed = False

    def feed(self, line):
        line = line.rstrip('\r\n')
        if self.done:
            return []
        if not line:
            return self._dispatch()
        field, _, value = line.partition(':')
        if field == 'data':
            self._data.append(value[1:] if value.startswith(' ') else value)
        return []                       # `event:` дублирует `type` данных; комментарии — пропуск

    def close(self):
        if self._closed:
            return []
        events = self._dispatch() if self._data else []
        self._closed = True
        if not self.done:
            raise ConnectionResetError('поток провайдера оборвался до message_stop')
        return events + [{'kind': 'finish', 'reason': self._finish or 'end_turn', 'usage': self._usage or None}]

    def _dispatch(self):
        if not self._data:
            return []
        data = '\n'.join(self._data)
        self._data = []
        try:
            event = json.loads(data)
        except ValueError:
            raise ConnectionResetError(f'поток провайдера: битое событие ({data[:92]!r})') from None
        if not isinstance(event, dict):
            raise ConnectionResetError('поток провайдера: событие — не объект')
        kind = event.get('type')
        if kind == 'error':
            raise StreamBodyError(_dumps(event.get('error')))
        if kind == 'message_start':
            self.reported_model = (event.get('message') or {}).get('model') or self.reported_model
            usage = (event.get('message') or {}).get('usage')
            if isinstance(usage, dict):
                self._usage = usage_rows(usage, self._usage)
        elif kind == 'content_block_start':
            block = event.get('content_block') or {}
            self._blocks[event.get('index', 0)] = [block.get('type'), block.get('id', ''), block.get('name', ''), '']
        elif kind == 'content_block_delta':
            return self._delta(event.get('index', 0), event.get('delta') or {})
        elif kind == 'content_block_stop':
            entry = self._blocks.pop(event.get('index', 0), None)
            if entry is not None and entry[0] == 'tool_use':
                return [call_event(entry[1], entry[2], entry[3])]
        elif kind == 'message_delta':
            delta = event.get('delta') or {}
            if delta.get('stop_reason'):
                self._finish = delta['stop_reason']
            if isinstance(event.get('usage'), dict):
                self._usage = usage_rows(event['usage'], self._usage)
        elif kind == 'message_stop':
            self.done = True
        return []

    def _delta(self, index, delta):
        kind = delta.get('type')
        if kind == 'text_delta' and delta.get('text'):
            return [{'kind': 'text', 'field': FIELD_CONTENT, 'text': delta['text']}]
        if kind == 'thinking_delta' and delta.get('thinking'):
            return [{'kind': 'text', 'field': FIELD_THINKING, 'text': delta['thinking']}]
        if kind == 'signature_delta' and delta.get('signature'):
            return [{'kind': 'signature', 'value': delta['signature']}]
        if kind == 'input_json_delta':
            entry = self._blocks.get(index)
            if entry is not None:
                entry[3] += delta.get('partial_json') or ''
        return []


def parse_whole(text):
    """Однократный ответ (`stream = false`) — все события одной порцией."""
    try:
        body = json.loads(text)
    except ValueError:
        raise ConnectionResetError(f'ответ провайдера — не JSON ({text[:92]!r})') from None
    if not isinstance(body, dict):
        raise ConnectionResetError('ответ провайдера — не объект')
    if body.get('type') == 'error':
        raise StreamBodyError(_dumps(body.get('error')))
    events = []
    for block in body.get('content') or ():
        kind = block.get('type') if isinstance(block, dict) else None
        if kind == 'thinking':
            if block.get('thinking'):
                events.append({'kind': 'text', 'field': FIELD_THINKING, 'text': block['thinking']})
            if block.get('signature'):
                events.append({'kind': 'signature', 'value': block['signature']})
        elif kind == 'text' and block.get('text'):
            events.append({'kind': 'text', 'field': FIELD_CONTENT, 'text': block['text']})
        elif kind == 'tool_use':
            events.append(call_event(block.get('id', ''), block.get('name', ''),
                                     _dumps(block.get('input') or {})))
    usage = usage_rows(body['usage']) if isinstance(body.get('usage'), dict) else None
    events.append({'kind': 'finish', 'reported_model': body.get('model'),
                   'reason': body.get('stop_reason') or 'end_turn', 'usage': usage})
    return events


class AnthropicFamily(family.Family):
    """Messages API: тело — `serialize`, поток — SSE с именованными событиями, ответ целиком — `parse_whole`."""
    name = 'ANTHROPIC'
    native_types = IMAGE_TYPES
    tool_result_attachments = True
    requires_max_tokens = True
    chat_path = '/messages'

    def serialize(self, request, quirks):
        return serialize(request, quirks)

    def wire_options(self, quirks):
        return {'api_version': API_VERSION}

    def request_headers(self, streaming, token, wire, *, url, body, now):
        headers = {'Content-Type': 'application/json', 'Accept': 'text/event-stream' if streaming
                   else 'application/json', 'anthropic-version': wire.get('api_version') or API_VERSION}
        if token:
            headers['x-api-key'] = token
        return headers

    def catalog_headers(self, token, wire, *, url=None, now=None):
        headers = {'Accept': 'application/json', 'anthropic-version': wire.get('api_version') or API_VERSION}
        if token:
            headers['x-api-key'] = token
        return headers

    def parser(self, wire):
        return StreamParser(wire)

    def parse_whole(self, text):
        return parse_whole(text)
