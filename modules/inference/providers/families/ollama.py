# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Семейство `OLLAMA_NATIVE` — родной API Ollama `/api/chat` (арх инференса §3, §8.2; ТЗ семейств, этап Э3). JSON
здесь — чужой протокол (граница линтера `modules/inference/providers/`).

Сериализатор: реплики — роли как есть (`system` посреди ленты Ollama принимает), картинки — `images` (base64) у
реплики, вызов — `tool_calls` (`function.name`, `function.arguments` объектом), результат — роль `tool` с
`tool_name` (имя — по id вызова из истории: у Ollama id вызова нет). Вложения ответа тула протокол не несёт
(`tool_result_attachments = False`) — их переносит общая сборка (арх §7.4). Сэмплинг и предел ответа — `options`
(`repetition_penalty` сборки — `repeat_penalty`, предел — `num_predict`).

Разборщик потока: NDJSON — строка на объект; `message.content` → текст, `message.thinking` → рассуждения,
`message.tool_calls` → вызовы целиком (id — свой: сборка пар ищет ответ по id); финал — `done: true` с `done_reason`;
строка `{"error": …}` — терминальная ошибка. Usage — счётчики финальной строки: `prompt_eval_count` → `input`,
`eval_count` → `output`."""
import base64
import json

from modules.inference.providers.errors import StreamBodyError
from modules.inference.providers.families import family
from modules.inference.providers.families.openai_chat import FIELD_CONTENT, FIELD_THINKING

IMAGE_TYPES = frozenset(('image/png', 'image/jpeg'))
ROLE_TOOL = 'tool'
#: Поля сэмплинга сборки → поля `options` Ollama.
SAMPLING_FIELDS = {'temperature': 'temperature', 'top_p': 'top_p', 'top_k': 'top_k', 'min_p': 'min_p',
                   'presence_penalty': 'presence_penalty', 'frequency_penalty': 'frequency_penalty',
                   'repetition_penalty': 'repeat_penalty'}
CALL_PREFIX = 'ollama_call_'


def _dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _content(content):
    """Содержимое → `(текст, картинки base64)`: части текста склеиваются в порядке ленты."""
    if isinstance(content, str):
        return content, []
    texts, images = [], []
    for part in content:
        if part['type'] == 'text':
            texts.append(part['text'])
        else:
            images.append(base64.b64encode(part['data']).decode('ascii'))
    return '\n'.join(texts), images


def _messages(request):
    names = {}
    out = []
    if request.get('system'):
        out.append({'role': 'system', 'content': request['system']})
    for item in request.get('messages', ()):
        role = item['role']
        if role == ROLE_TOOL:
            if not isinstance(item.get('content', ''), str):
                raise TypeError('ответ тула для Ollama — строка: вложения переносит общая сборка '
                                '(tool_result_attachments = False), а пришли части')
            call_id = item['tool_call_id']
            if call_id not in names:
                raise TypeError(f'результат тула без вызова в истории (id {call_id!r}): Ollama сводит пару по имени')
            out.append({'role': ROLE_TOOL, 'content': item.get('content', ''), 'tool_name': names[call_id]})
            continue
        text, images = _content(item.get('content', ''))
        message = {'role': role, 'content': text}
        if images:
            message['images'] = images
        calls = item.get('tool_calls')
        if calls:
            for call in calls:
                names[call['id']] = call['name']
            message['tool_calls'] = [{'function': {'name': call['name'], 'arguments': call.get('arguments') or {}}}
                                     for call in calls]
        out.append(message)
    return out


def serialize(request, quirks):
    """Нейтральный запрос сборщика → тело `/api/chat` (строка JSON)."""
    body = {'model': request['model'], 'messages': _messages(request), 'stream': bool(request.get('stream', True))}
    if request.get('tools'):
        body['tools'] = [{'type': 'function', 'function': {'name': tool['name'], 'description': tool['description'],
                                                           'parameters': tool['parameters']}}
                         for tool in request['tools']]
    options = {}
    for name, value in (request.get('sampling') or {}).items():
        if name not in SAMPLING_FIELDS:
            raise ValueError(f'поле сэмплинга «{name}» Ollama не принимает (белый список диалекта его пропустил)')
        options[SAMPLING_FIELDS[name]] = value
    if request.get('max_tokens') is not None:
        options['num_predict'] = request['max_tokens']
    if options:
        body['options'] = options
    return _dumps(body)


def usage_rows(chunk):
    rows = {}
    for row, key in (('input', 'prompt_eval_count'), ('output', 'eval_count')):
        value = chunk.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            rows[row] = value
    return rows


class _Reader:
    def __init__(self):
        self.calls = 0

    def events(self, chunk):
        if 'error' in chunk:
            raise StreamBodyError(_dumps(chunk['error']))
        message = chunk.get('message') if isinstance(chunk.get('message'), dict) else {}
        out = []
        if isinstance(message.get('thinking'), str) and message['thinking']:
            out.append({'kind': 'text', 'field': FIELD_THINKING, 'text': message['thinking']})
        if isinstance(message.get('content'), str) and message['content']:
            out.append({'kind': 'text', 'field': FIELD_CONTENT, 'text': message['content']})
        for call in message.get('tool_calls') or ():
            function = call.get('function') if isinstance(call, dict) else None
            if not isinstance(function, dict):
                continue
            self.calls += 1
            arguments = function.get('arguments')
            if isinstance(arguments, dict):
                out.append({'kind': 'tool_call', 'id': call.get('id') or f'{CALL_PREFIX}{self.calls}',
                            'name': function.get('name', ''), 'arguments': arguments})
            else:
                out.append({'kind': 'tool_call_raw', 'name': function.get('name', ''),
                            'arguments_text': arguments if isinstance(arguments, str) else _dumps(arguments)})
        return out


def _object(line):
    try:
        chunk = json.loads(line)
    except ValueError:
        raise ConnectionResetError(f'поток провайдера: битая строка ({line[:92]!r})') from None
    if not isinstance(chunk, dict):
        raise ConnectionResetError('поток провайдера: строка — не объект')
    return chunk


class StreamParser:
    """Разбор NDJSON построчно: `feed(строка)` → события; `done` — пришла строка `done: true`."""

    def __init__(self, wire):
        self._reader = _Reader()
        self.reported_model = None
        self._finish = None
        self._usage = None
        self.done = False
        self._closed = False

    def feed(self, line):
        line = line.strip()
        if self.done or not line:
            return []
        chunk = _object(line)
        self.reported_model = chunk.get('model') or self.reported_model
        events = self._reader.events(chunk)
        if chunk.get('done') is True:
            self.done = True
            self._finish = chunk.get('done_reason') or 'stop'
            self._usage = usage_rows(chunk)
        return events

    def close(self):
        if self._closed:
            return []
        self._closed = True
        if not self.done:
            raise ConnectionResetError('поток провайдера оборвался до строки done')
        return [{'kind': 'finish', 'reason': self._finish, 'usage': self._usage}]


def parse_whole(text):
    chunk = _object(text.strip())
    events = _Reader().events(chunk)
    return events + [{'kind': 'finish', 'reported_model': chunk.get('model'),
                      'reason': chunk.get('done_reason') or 'stop', 'usage': usage_rows(chunk)}]


class OllamaFamily(family.Family):
    """Родной API Ollama: тело — `serialize`, поток — NDJSON, ответ целиком — `parse_whole`."""
    name = 'OLLAMA_NATIVE'
    native_types = IMAGE_TYPES
    tool_result_attachments = False
    chat_path = '/api/chat'

    def serialize(self, request, quirks):
        return serialize(request, quirks)

    def request_headers(self, streaming, token, wire, *, url, body, now):
        headers = {'Content-Type': 'application/json', 'Accept': 'application/x-ndjson' if streaming
                   else 'application/json'}
        if token:
            headers['Authorization'] = f'Bearer {token}'      # Ollama за обратным прокси с ключом
        return headers

    def parser(self, wire):
        return StreamParser(wire)

    def parse_whole(self, text):
        return parse_whole(text)
