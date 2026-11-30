# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Семейство `OPENAI_CHAT` (арх инференса §8.2; ТЗ 2.2 §2.6): сериализатор нейтрального запроса в тело Chat Completions
и парсер ответа — потока SSE построчно и однократного ответа целиком. JSON здесь — чужой протокол (граница линтера
`modules/inference/providers/`); тела актов возят строки потока и байты, JSON не трогают.

Сериализатор: `system` — первой репликой; тулы — функциями (`tools`, только если сборщик положил их в поле);
`tool_choice` — по `tool_choice_mode` диалекта (постоянен всю жизнь агента — кеш); предел ответа — полем
`max_tokens_field`; `stream_options.include_usage` — по `stream_usage_optin` и только у потока; сэмплинг — полями верхнего
уровня (белый список диалекта применён сборкой); пара вызов ↔ результат — `tool_calls` и `role=tool`; рассуждения прошлых
реплик — `reasoning_content` только там, где диалект требует эха. Порядок ключей фиксирован кодом: один запрос — одни
байты (кеш-инвариант §7.2).

Вложения: реплика со списком частей — `content` частями `text` и `image_url` (data-URL base64; доставляемые типы —
`IMAGE_TYPES`), без вложений — строкой, как была. Ответ тула вложений не несёт (`role=tool` — только текст): семейство
объявляет это `tool_result_attachments = False`, и перенос вложений делает общая сборка (арх §7.4); сюда ответ тула
приходит строкой. Имён адаптер не ставит и не знает.

Парсер потока: строки `data:` копятся до пустой строки (граница события SSE), комментарии `:` пропускаются, `[DONE]` —
конец; дельта `choices[0].delta` — текст `content`, рассуждения `reasoning_content` / `reasoning`, `tool_calls[i]` —
накопление `id` / `function.name` / `function.arguments` по индексу; вызовы уходят наружу собранными, по порядку
индексов, когда пришла причина конца (`finish_reason`) или конец потока; аргументы не разобрались — сырой вызов.
Событие `{"error": …}` в теле — терминальная ошибка потока; поток кончился без конца — обрыв сети."""
import base64
import json

from modules.inference.providers.errors import StreamBodyError
from modules.inference.providers.families import family

FIELD_CONTENT = 'content'
FIELD_THINKING = 'thinking'
DONE = '[DONE]'
#: Строки usage провайдера → строки паспорта (арх §9.3): путь в объекте usage.
USAGE_PATHS = (('input', ('prompt_tokens',)), ('output', ('completion_tokens',)),
               ('cached_read', ('prompt_tokens_details', 'cached_tokens')),
               ('reasoning', ('completion_tokens_details', 'reasoning_tokens')))
#: Ключи рассуждений в дельте: DeepSeek, vLLM, LM Studio — `reasoning_content`; OpenRouter — `reasoning`.
REASONING_KEYS = ('reasoning_content', 'reasoning')
ROLE_TOOL = 'tool'
#: Картинки, которые Chat Completions принимает частью `image_url` (data-URL).
IMAGE_TYPES = frozenset(('image/png', 'image/jpeg', 'image/gif', 'image/webp'))


#: Способы `continuation` у OpenAI-совместимых движков (арх §17а): полуответ — последней репликой ассистента;
#: `prefix_flag` (Mistral) — с флагом `prefix`, `continue_final_message` (vLLM) — флагами запроса, `autoprefill`
#: (llama.cpp) — сервер дописывает последнюю реплику ассистента сам.
CONTINUATION_STYLES = ('autoprefill', 'prefix_flag', 'continue_final_message')


def _dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def serialize(request, quirks):
    """Нейтральный запрос сборщика → тело запроса Chat Completions (строка JSON)."""
    stream = bool(request.get('stream', True))
    messages = []
    if request.get('system'):
        messages.append({'role': 'system', 'content': request['system']})
    for item in request.get('messages', ()):
        messages.append(_message(item, quirks))
    style = request.get('continuation')
    if style == 'prefix_flag':
        messages[-1]['prefix'] = True
    body = {'model': request['model'], 'messages': messages, 'stream': stream}
    if style == 'continue_final_message':
        body['continue_final_message'] = True
        body['add_generation_prompt'] = False
    if stream and quirks.stream_usage_optin:
        body['stream_options'] = {'include_usage': True}
    if request.get('tools'):
        body['tools'] = [{'type': 'function', 'function': {'name': tool['name'], 'description': tool['description'],
                                                           'parameters': tool['parameters']}}
                         for tool in request['tools']]
    if quirks.tool_choice_mode and body.get('tools'):
        body['tool_choice'] = quirks.tool_choice_mode   # без тулов выбор тула не шлётся (стандарт OpenAI)
    if request.get('max_tokens') is not None:
        body[quirks.max_tokens_field] = request['max_tokens']
    for name, value in (request.get('sampling') or {}).items():
        if name == 'temperature' and value == 0 and quirks.temp_zero_workaround:
            value = quirks.temp_zero_workaround          # Groq отвергает ноль (арх §4.2)
        body[name] = value
    if quirks.keep_special_tokens:
        body['skip_special_tokens'] = False
    return _dumps(body)


def _content(content):
    """Содержимое реплики: строка как есть; части — `text` и `image_url` с data-URL."""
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


def _tool_text(content):
    """Текст ответа тула. Части сюда не приходят: семейство объявило `tool_result_attachments = False`, и вложения
    перенесла сборка; части — нарушение договора сборки, а не повод что-то выкинуть молча."""
    if not isinstance(content, str):
        raise TypeError('ответ тула для Chat Completions — строка: вложения переносит общая сборка '
                        '(tool_result_attachments = False), а пришли части')
    return content


def _message(item, quirks):
    role = item['role']
    if role == ROLE_TOOL:
        return {'role': ROLE_TOOL, 'tool_call_id': item['tool_call_id'], 'content': _tool_text(item.get('content', ''))}
    out = {'role': role, 'content': _content(item.get('content', ''))}
    calls = item.get('tool_calls')
    if calls:
        out['tool_calls'] = [{'id': call['id'], 'type': 'function',
                              'function': {'name': call['name'], 'arguments': _dumps(call.get('arguments') or {})}}
                             for call in calls]
    if role == 'assistant' and quirks.requires_reasoning_echo:
        out['reasoning_content'] = item.get('reasoning') or ''
    return out


def wire_options(quirks):
    """Что парсеру нужно знать о диалекте — значения для опций `begin` (тело акта конфигурации не видит)."""
    return {'sse_comment_skip': quirks.sse_comment_skip, 'stream_error_in_body': quirks.stream_error_in_body,
            'auth_header': quirks.auth_header, 'usage_container': quirks.usage_container}


def auth_headers(token, wire):
    """Ключ провайдера: `Authorization: Bearer` либо заголовок диалекта (`auth_header`, Azure — `api-key`)."""
    if not token:
        return {}
    name = (wire or {}).get('auth_header')
    return {name: token} if name else {'Authorization': f'Bearer {token}'}


class StreamParser:
    """Разбор потока SSE построчно: `feed(строка)` → события; `done` — пришёл `[DONE]`; `close()` — конец потока."""

    def __init__(self, flags):
        self._flags = dict(flags or {})
        self._data = []
        self._calls = {}                # индекс → [id, имя, аргументы-текст]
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
        if line.startswith(':'):
            return []                   # комментарий SSE (OpenRouter: `: OPENROUTER PROCESSING`)
        field, _, value = line.partition(':')
        if field == 'data':
            self._data.append(value[1:] if value.startswith(' ') else value)
        return []

    def close(self):
        """Конец потока: недоставленное событие, собранные вызовы и финал; конца не было — обрыв."""
        if self._closed:
            return []
        events = self._dispatch() if self._data else []
        self._closed = True
        if not self.done and self._finish is None:
            raise ConnectionResetError('поток провайдера оборвался до конца ответа')
        return events + self._final()

    def _dispatch(self):
        if not self._data:
            return []
        data = '\n'.join(self._data)
        self._data = []
        if data.strip() == DONE:
            self.done = True
            return []
        try:
            chunk = json.loads(data)
        except ValueError:
            raise ConnectionResetError(f'поток провайдера: битое событие ({data[:92]!r})') from None
        if not isinstance(chunk, dict):
            raise ConnectionResetError('поток провайдера: событие — не объект')
        if 'error' in chunk:
            raise StreamBodyError(_dumps(chunk['error']))
        self.reported_model = chunk.get('model') or self.reported_model
        container = chunk.get(self._flags.get('usage_container')) if self._flags.get('usage_container') else chunk
        usage = container.get('usage') if isinstance(container, dict) else None
        if isinstance(usage, dict):
            self._usage = usage_rows(usage)
        events = []
        for choice in chunk.get('choices') or ():
            if not isinstance(choice, dict) or choice.get('index', 0) != 0:
                continue
            events.extend(self._delta(choice.get('delta') or {}))
            if choice.get('finish_reason'):
                self._finish = choice['finish_reason']
                events.extend(self._flush_calls())
        return events

    def _delta(self, delta):
        events = []
        for key in REASONING_KEYS:
            if isinstance(delta.get(key), str) and delta[key]:
                events.append({'kind': 'text', 'field': FIELD_THINKING, 'text': delta[key]})
        for key in ('content', 'refusal'):
            if isinstance(delta.get(key), str) and delta[key]:
                events.append({'kind': 'text', 'field': FIELD_CONTENT, 'text': delta[key]})
        for part in delta.get('tool_calls') or ():
            index = part.get('index', 0)
            entry = self._calls.setdefault(index, ['', '', ''])
            function = part.get('function') or {}
            if part.get('id'):
                entry[0] = part['id']
            if function.get('name'):
                entry[1] += function['name']
            if function.get('arguments'):
                entry[2] += function['arguments']
        return events

    def _flush_calls(self):
        calls, self._calls = self._calls, {}
        return [call_event(call_id, name, arguments) for _index, (call_id, name, arguments) in sorted(calls.items())]

    def _final(self):
        return self._flush_calls() + [{'kind': 'finish', 'reason': self._finish or 'stop', 'usage': self._usage}]


def call_event(call_id, name, arguments_text):
    """Собранный нативный вызов: аргументы — объект JSON; не разобрались или не объект — сырой вызов (текстом)."""
    try:
        arguments = json.loads(arguments_text) if arguments_text.strip() else {}
    except ValueError:
        arguments = None
    if not isinstance(arguments, dict):
        return {'kind': 'tool_call_raw', 'name': name, 'arguments_text': arguments_text}
    return {'kind': 'tool_call', 'id': call_id, 'name': name, 'arguments': arguments}


def parse_whole(text):
    """Однократный ответ (`streaming = false`) — все события одной порцией: рассуждения, текст, вызовы, финал."""
    try:
        body = json.loads(text)
    except ValueError:
        raise ConnectionResetError(f'ответ провайдера — не JSON ({text[:92]!r})') from None
    if isinstance(body, dict) and 'error' in body:
        raise StreamBodyError(_dumps(body['error']))
    choice = (body.get('choices') or [{}])[0] if isinstance(body, dict) else {}
    message = choice.get('message') or {}
    events = []
    for key in REASONING_KEYS:
        if isinstance(message.get(key), str) and message[key]:
            events.append({'kind': 'text', 'field': FIELD_THINKING, 'text': message[key]})
    for key in ('content', 'refusal'):
        if isinstance(message.get(key), str) and message[key]:
            events.append({'kind': 'text', 'field': FIELD_CONTENT, 'text': message[key]})
    for call in message.get('tool_calls') or ():
        function = call.get('function') or {}
        events.append(call_event(call.get('id', ''), function.get('name', ''), function.get('arguments') or ''))
    usage = usage_rows(body['usage']) if isinstance(body.get('usage'), dict) else None
    events.append({'kind': 'finish', 'reported_model': body.get('model'),
                   'reason': choice.get('finish_reason') or 'stop', 'usage': usage})
    return events


def usage_rows(usage):
    """Строки паспорта из usage провайдера — только присланные (absent ≠ 0)."""
    rows = {}
    for row, path in USAGE_PATHS:
        value = usage
        for key in path:
            value = value.get(key) if isinstance(value, dict) else None
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            rows[row] = value
    return rows


class OpenAIChatFamily(family.Family):
    """Chat Completions и совместимые: тело — `serialize`, поток — SSE (`StreamParser`), ответ целиком —
    `parse_whole`."""
    name = 'OPENAI_CHAT'
    native_types = IMAGE_TYPES
    #: `role=tool` в Chat Completions — только текст.
    tool_result_attachments = False
    continuation_styles = frozenset(CONTINUATION_STYLES)
    chat_path = '/chat/completions'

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

    def parser(self, flags):
        return StreamParser(flags)

    def parse_whole(self, text):
        return parse_whole(text)
