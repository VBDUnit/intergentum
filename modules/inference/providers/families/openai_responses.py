# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Семейство `OPENAI_RESPONSES` — Responses API (`/responses`; арх инференса §3, §8.2; ТЗ семейств, этап Э4). JSON
здесь — чужой протокол (граница линтера `modules/inference/providers/`).

Сериализатор: `instructions` — system; история — элементы `input`: сообщения (`input_text` / `input_image` у
пользователя, `output_text` у ассистента), вызов — элемент `function_call` (`call_id`, имя, аргументы строкой JSON),
результат — `function_call_output` (`call_id`, текст; флага ошибки у протокола нет). Рассуждение прошлой реплики —
элемент `reasoning` с `encrypted_content` (подпись, полученная в потоке) перед репликой. Хранения на стороне OpenAI нет
(`store: false`): история едет целиком в каждом запросе, зашифрованные рассуждения — по `include`. Вложения ответа тула
протокол здесь не несёт (`tool_result_attachments = False`) — их переносит общая сборка (арх §7.4). Предел ответа —
`max_output_tokens`. Ключ — `Authorization: Bearer` либо заголовок диалекта (`auth_header`: Azure — `api-key`).

Разборщик потока: SSE с типизированными событиями — `response.output_text.delta` → текст,
`response.reasoning_summary_text.delta` / `response.reasoning_text.delta` → рассуждения,
`response.function_call_arguments.delta` → аргументы вызова, `response.output_item.done` → готовый вызов
(`function_call`) или подпись (`reasoning.encrypted_content`); финал — `response.completed` (причина `completed`) или
`response.incomplete` (причина — `incomplete_details.reason`); `response.failed` и `error` — терминальная ошибка;
прочие события — пропуск. Usage — в финальном `response`: `input_tokens` (включает кеш), `cached_tokens`,
`output_tokens`, `reasoning_tokens`."""
import base64
import json

from modules.inference.providers.errors import StreamBodyError
from modules.inference.providers.families import family
from modules.inference.providers.families.openai_chat import (FIELD_CONTENT, FIELD_THINKING, auth_headers,
                                                              call_event, wire_options)

IMAGE_TYPES = frozenset(('image/png', 'image/jpeg', 'image/gif', 'image/webp'))
ROLE_TOOL = 'tool'
FINAL_EVENTS = {'response.completed': 'completed', 'response.incomplete': None}
TEXT_EVENTS = {'response.output_text.delta': FIELD_CONTENT, 'response.reasoning_summary_text.delta': FIELD_THINKING,
               'response.reasoning_text.delta': FIELD_THINKING}
USAGE_PATHS = (('input', ('input_tokens',)), ('cached_read', ('input_tokens_details', 'cached_tokens')),
               ('output', ('output_tokens',)), ('reasoning', ('output_tokens_details', 'reasoning_tokens')))


def _dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _user_parts(content):
    if isinstance(content, str):
        return [{'type': 'input_text', 'text': content}]
    out = []
    for part in content:
        if part['type'] == 'text':
            out.append({'type': 'input_text', 'text': part['text']})
        else:
            encoded = base64.b64encode(part['data']).decode('ascii')
            out.append({'type': 'input_image', 'image_url': f'data:{part["media_type"]};base64,{encoded}'})
    return out


def _items(messages):
    out = []
    for item in messages:
        role = item['role']
        if role == ROLE_TOOL:
            if not isinstance(item.get('content', ''), str):
                raise TypeError('ответ тула для Responses — строка: вложения переносит общая сборка '
                                '(tool_result_attachments = False), а пришли части')
            out.append({'type': 'function_call_output', 'call_id': item['tool_call_id'],
                        'output': item.get('content', '')})
            continue
        if role == 'assistant':
            if item.get('reasoning_signature'):
                out.append({'type': 'reasoning', 'encrypted_content': item['reasoning_signature'], 'summary': []})
            if item.get('content'):
                text = item['content'] if isinstance(item['content'], str) else ''.join(
                    part['text'] for part in item['content'] if part['type'] == 'text')
                out.append({'role': 'assistant', 'content': [{'type': 'output_text', 'text': text}]})
            for call in item.get('tool_calls') or ():
                out.append({'type': 'function_call', 'call_id': call['id'], 'name': call['name'],
                            'arguments': _dumps(call.get('arguments') or {})})
            continue
        out.append({'role': role if role in ('user', 'system', 'developer') else 'user',
                    'content': _user_parts(item.get('content', ''))})
    return out


def serialize(request, quirks):
    """Нейтральный запрос сборщика → тело запроса Responses API (строка JSON)."""
    body = {'model': request['model']}
    if request.get('system'):
        body['instructions'] = request['system']
    body['input'] = _items(request.get('messages', ()))
    body['stream'] = bool(request.get('stream', True))
    body['store'] = False
    body['include'] = ['reasoning.encrypted_content']
    if request.get('tools'):
        body['tools'] = [{'type': 'function', 'name': tool['name'], 'description': tool['description'],
                          'parameters': tool['parameters']} for tool in request['tools']]
    if request.get('max_tokens') is not None:
        body['max_output_tokens'] = request['max_tokens']
    for name, value in (request.get('sampling') or {}).items():
        body[name] = value
    return _dumps(body)


def usage_rows(usage):
    rows = {}
    for row, path in USAGE_PATHS:
        value = usage
        for key in path:
            value = value.get(key) if isinstance(value, dict) else None
        if isinstance(value, int) and not isinstance(value, bool):
            rows[row] = value
    return rows


def _item_events(item):
    """Готовый элемент вывода → события: вызов, подпись рассуждения."""
    kind = item.get('type') if isinstance(item, dict) else None
    if kind == 'function_call':
        return [call_event(item.get('call_id', ''), item.get('name', ''), item.get('arguments') or '')]
    if kind == 'reasoning' and item.get('encrypted_content'):
        return [{'kind': 'signature', 'value': item['encrypted_content']}]
    return []


def _failure(event):
    detail = event.get('error') or (event.get('response') or {}).get('error') or event
    return StreamBodyError(_dumps(detail))


class StreamParser:
    """Разбор потока SSE построчно; конец — финальное событие `response.completed` / `response.incomplete`."""

    def __init__(self, wire):
        self._data = []
        self._refusal_parts = set()
        self.reported_model = None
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
            raise ConnectionResetError('поток провайдера оборвался до финального события')
        return events + [{'kind': 'finish', 'reason': self._finish, 'usage': self._usage}]

    def _refusal(self, position, text, *, snapshot):
        if not isinstance(text, str) or not text:
            return []
        if snapshot and position in self._refusal_parts:
            return []
        self._refusal_parts.add(position)
        return [{'kind': 'text', 'field': FIELD_CONTENT, 'text': text}]

    def _refusals_in(self, item, output_index):
        events = []
        if isinstance(item, dict) and item.get('type') == 'message':
            for index, part in enumerate(item.get('content') or ()):
                if isinstance(part, dict) and part.get('type') == 'refusal':
                    events.extend(self._refusal((output_index, index), part.get('refusal'), snapshot=True))
        return events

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
        if kind in ('response.failed', 'error'):
            raise _failure(event)
        response = event.get('response')
        if isinstance(response, dict) and response.get('model'):
            self.reported_model = response['model']
        if kind in TEXT_EVENTS and isinstance(event.get('delta'), str) and event['delta']:
            return [{'kind': 'text', 'field': TEXT_EVENTS[kind], 'text': event['delta']}]
        if kind in ('response.refusal.delta', 'response.refusal.done'):
            delta = kind == 'response.refusal.delta'
            return self._refusal((event.get('output_index', 0), event.get('content_index', 0)),
                                 event.get('delta' if delta else 'refusal'), snapshot=not delta)
        if kind == 'response.output_item.done':
            item = event.get('item')
            return self._refusals_in(item, event.get('output_index', 0)) + _item_events(item)
        if kind in FINAL_EVENTS:
            response = event.get('response') or {}
            reason = FINAL_EVENTS[kind] or (response.get('incomplete_details') or {}).get('reason') or 'incomplete'
            self._finish = reason
            if isinstance(response.get('usage'), dict):
                self._usage = usage_rows(response['usage'])
            self.done = True
            return [event for index, item in enumerate(response.get('output') or ())
                    for event in self._refusals_in(item, index)]
        return []


def parse_whole(text):
    try:
        response = json.loads(text)
    except ValueError:
        raise ConnectionResetError(f'ответ провайдера — не JSON ({text[:92]!r})') from None
    if not isinstance(response, dict):
        raise ConnectionResetError('ответ провайдера — не объект')
    if response.get('error') or response.get('status') == 'failed':
        raise _failure(response)
    events = []
    for item in response.get('output') or ():
        if not isinstance(item, dict):
            continue
        if item.get('type') == 'reasoning':
            for summary in item.get('summary') or ():
                if isinstance(summary, dict) and summary.get('text'):
                    events.append({'kind': 'text', 'field': FIELD_THINKING, 'text': summary['text']})
        elif item.get('type') == 'message':
            for part in item.get('content') or ():
                if isinstance(part, dict) and part.get('type') in ('refusal', 'output_text'):
                    text = part.get('refusal' if part['type'] == 'refusal' else 'text')
                    if isinstance(text, str) and text:
                        events.append({'kind': 'text', 'field': FIELD_CONTENT, 'text': text})
        events.extend(_item_events(item))
    reason = 'completed' if response.get('status') == 'completed' else (
        (response.get('incomplete_details') or {}).get('reason') or response.get('status') or 'completed')
    usage = usage_rows(response['usage']) if isinstance(response.get('usage'), dict) else None
    return events + [{'kind': 'finish', 'reported_model': response.get('model'), 'reason': reason, 'usage': usage}]


class OpenAIResponsesFamily(family.Family):
    """Responses API: тело — `serialize`, поток — SSE с типизированными событиями, ответ целиком — `parse_whole`."""
    name = 'OPENAI_RESPONSES'
    native_types = IMAGE_TYPES
    tool_result_attachments = False
    chat_path = '/responses'

    def serialize(self, request, quirks):
        return serialize(request, quirks)

    def wire_options(self, quirks):
        return wire_options(quirks)

    def request_headers(self, streaming, token, wire, *, url, body, now):
        headers = {'Content-Type': 'application/json', 'Accept': 'text/event-stream' if streaming
                   else 'application/json'}
        headers.update(auth_headers(token, wire))
        return headers

    def catalog_headers(self, token, wire, *, url=None, now=None):
        return {'Accept': 'application/json', **auth_headers(token, wire)}

    def parser(self, wire):
        return StreamParser(wire)

    def parse_whole(self, text):
        return parse_whole(text)
