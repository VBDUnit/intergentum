# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Семейство `COHERE` — Chat API v2 (`/v2/chat`; арх инференса §3, §8.2; ТЗ семейств, этап Э5). JSON здесь — чужой
протокол (граница линтера `modules/inference/providers/`).

Сериализатор: реплики — роли как у OpenAI (`system` первой и посреди ленты — родной), картинки — части `image_url`
(data-URL), вызов — `tool_calls` (аргументы строкой JSON), результат — роль `tool` с `tool_call_id` (текст). Вложения
ответа тула протокол здесь не несёт (`tool_result_attachments = False`) — их переносит общая сборка (арх §7.4).
Сэмплинг: `top_p` → `p`, `top_k` → `k`; предел ответа — `max_tokens`.

Разборщик потока: SSE с событиями `content-delta` → текст, `tool-plan-delta` → рассуждения (план тулов модели),
`tool-call-start` / `tool-call-delta` / `tool-call-end` → вызов (уходит собранным по `tool-call-end`), финал —
`message-end` с `finish_reason`; прочие события — пропуск, `data: [DONE]` — пропуск. Usage — `tokens` (весь вход),
иначе `billed_units`."""
import base64
import json

from modules.inference.providers.errors import StreamBodyError
from modules.inference.providers.families import family
from modules.inference.providers.families.openai_chat import FIELD_CONTENT, FIELD_THINKING, call_event

IMAGE_TYPES = frozenset(('image/png', 'image/jpeg', 'image/gif', 'image/webp'))
ROLE_TOOL = 'tool'
SAMPLING_FIELDS = {'temperature': 'temperature', 'top_p': 'p', 'top_k': 'k', 'presence_penalty': 'presence_penalty',
                   'frequency_penalty': 'frequency_penalty'}


def _dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _content(content):
    if isinstance(content, str):
        return content
    out = []
    for part in content:
        if part['type'] == 'text':
            out.append({'type': 'text', 'text': part['text']})
        else:
            encoded = base64.b64encode(part['data']).decode('ascii')
            out.append({'type': 'image_url', 'image_url': {'url': f'data:{part["media_type"]};base64,{encoded}'}})
    return out


def _message(item):
    role = item['role']
    if role == ROLE_TOOL:
        if not isinstance(item.get('content', ''), str):
            raise TypeError('ответ тула для Cohere — строка: вложения переносит общая сборка '
                            '(tool_result_attachments = False), а пришли части')
        return {'role': ROLE_TOOL, 'tool_call_id': item['tool_call_id'], 'content': item.get('content', '')}
    out = {'role': role, 'content': _content(item.get('content', ''))}
    calls = item.get('tool_calls')
    if calls:
        out['tool_calls'] = [{'id': call['id'], 'type': 'function',
                              'function': {'name': call['name'], 'arguments': _dumps(call.get('arguments') or {})}}
                             for call in calls]
    return out


def serialize(request, quirks):
    """Нейтральный запрос сборщика → тело `/v2/chat` (строка JSON)."""
    messages = []
    if request.get('system'):
        messages.append({'role': 'system', 'content': request['system']})
    messages.extend(_message(item) for item in request.get('messages', ()))
    body = {'model': request['model'], 'messages': messages, 'stream': bool(request.get('stream', True))}
    if request.get('tools'):
        body['tools'] = [{'type': 'function', 'function': {'name': tool['name'], 'description': tool['description'],
                                                           'parameters': tool['parameters']}}
                         for tool in request['tools']]
    if request.get('max_tokens') is not None:
        body['max_tokens'] = request['max_tokens']
    for name, value in (request.get('sampling') or {}).items():
        if name not in SAMPLING_FIELDS:
            raise ValueError(f'поле сэмплинга «{name}» Cohere не принимает (белый список диалекта его пропустил)')
        body[SAMPLING_FIELDS[name]] = value
    return _dumps(body)


def usage_rows(usage):
    tokens = usage.get('tokens') if isinstance(usage.get('tokens'), dict) else usage.get('billed_units')
    rows = {}
    if isinstance(tokens, dict):
        for row, key in (('input', 'input_tokens'), ('output', 'output_tokens')):
            value = tokens.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                rows[row] = int(value)
    return rows


class StreamParser:
    """Разбор потока SSE построчно; конец — `message-end`."""

    def __init__(self, wire):
        self._data = []
        self._calls = {}                # индекс → [id, имя, аргументы-текст]
        self._finish = None
        self._usage = None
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
        return []

    def close(self):
        if self._closed:
            return []
        events = self._dispatch() if self._data else []
        self._closed = True
        if not self.done:
            raise ConnectionResetError('поток провайдера оборвался до message-end')
        return events + [{'kind': 'finish', 'reason': self._finish or 'COMPLETE', 'usage': self._usage}]

    def _dispatch(self):
        if not self._data:
            return []
        data = '\n'.join(self._data)
        self._data = []
        if data.strip() == '[DONE]':
            return []
        try:
            event = json.loads(data)
        except ValueError:
            raise ConnectionResetError(f'поток провайдера: битое событие ({data[:92]!r})') from None
        if not isinstance(event, dict):
            raise ConnectionResetError('поток провайдера: событие — не объект')
        kind = event.get('type')
        message = ((event.get('delta') or {}).get('message') or {}) if isinstance(event.get('delta'), dict) else {}
        if kind == 'content-delta':
            text = (message.get('content') or {}).get('text')
            return [{'kind': 'text', 'field': FIELD_CONTENT, 'text': text}] if text else []
        if kind == 'tool-plan-delta':
            text = message.get('tool_plan')
            return [{'kind': 'text', 'field': FIELD_THINKING, 'text': text}] if text else []
        if kind == 'tool-call-start':
            call = message.get('tool_calls') or {}
            function = call.get('function') or {}
            self._calls[event.get('index', 0)] = [call.get('id', ''), function.get('name', ''),
                                                  function.get('arguments') or '']
        elif kind == 'tool-call-delta':
            entry = self._calls.get(event.get('index', 0))
            if entry is not None:
                entry[2] += ((message.get('tool_calls') or {}).get('function') or {}).get('arguments') or ''
        elif kind == 'tool-call-end':
            entry = self._calls.pop(event.get('index', 0), None)
            if entry is not None:
                return [call_event(*entry)]
        elif kind == 'message-end':
            delta = event.get('delta') or {}
            self._finish = delta.get('finish_reason') or 'COMPLETE'
            if delta.get('error'):
                raise StreamBodyError(_dumps(delta['error']))
            if isinstance(delta.get('usage'), dict):
                self._usage = usage_rows(delta['usage'])
            self.done = True
        return []


def parse_whole(text):
    try:
        body = json.loads(text)
    except ValueError:
        raise ConnectionResetError(f'ответ провайдера — не JSON ({text[:92]!r})') from None
    if not isinstance(body, dict):
        raise ConnectionResetError('ответ провайдера — не объект')
    if isinstance(body.get('message'), str) or 'error' in body:
        raise StreamBodyError(_dumps(body))          # ошибка Cohere — `{"message": "текст"}`
    message = body.get('message') or {}
    events = []
    if message.get('tool_plan'):
        events.append({'kind': 'text', 'field': FIELD_THINKING, 'text': message['tool_plan']})
    for part in message.get('content') or ():
        if isinstance(part, dict) and part.get('type') == 'text' and part.get('text'):
            events.append({'kind': 'text', 'field': FIELD_CONTENT, 'text': part['text']})
    for call in message.get('tool_calls') or ():
        function = call.get('function') or {}
        events.append(call_event(call.get('id', ''), function.get('name', ''), function.get('arguments') or ''))
    usage = usage_rows(body['usage']) if isinstance(body.get('usage'), dict) else None
    return events + [{'kind': 'finish', 'reason': body.get('finish_reason') or 'COMPLETE', 'usage': usage}]


class CohereFamily(family.Family):
    """Chat API v2: тело — `serialize`, поток — SSE с событиями Cohere, ответ целиком — `parse_whole`."""
    name = 'COHERE'
    native_types = IMAGE_TYPES
    tool_result_attachments = False
    chat_path = '/v2/chat'

    def serialize(self, request, quirks):
        return serialize(request, quirks)

    def request_headers(self, streaming, token, wire, *, url, body, now):
        headers = {'Content-Type': 'application/json', 'Accept': 'text/event-stream' if streaming
                   else 'application/json'}
        if token:
            headers['Authorization'] = f'Bearer {token}'
        return headers

    def parser(self, wire):
        return StreamParser(wire)

    def parse_whole(self, text):
        return parse_whole(text)
