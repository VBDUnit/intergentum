# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Семейство `GEMINI` — `generateContent` / `streamGenerateContent` (арх инференса §3, §8.2; ТЗ семейств, этап Э2;
решение владельца 02.11: этот API, не новый Interactions). JSON здесь — чужой протокол (граница линтера
`modules/inference/providers/`).

Адрес: модель — в пути (`/models/{модель}:streamGenerateContent?alt=sse`; без `alt=sse` поток пришёл бы одним
JSON-массивом частями), однократный ответ — `:generateContent`. Ключ — заголовком `x-goog-api-key`.

Сериализатор: `systemInstruction`; реплики — `contents` с ролями `user` / `model`; тулы — `functionDeclarations`;
вызов — часть `functionCall` (имя, аргументы, id), результат — `functionResponse` в ходе пользователя (имя — по id
вызова из истории; ответ `{"result": текст}`, ошибка — `{"error": текст}`); подряд идущие результаты и реплики
пользователя — один ход. Вложения ответа тула протокол здесь не несёт (`tool_result_attachments = False`): их
переносит общая сборка (арх §7.4). Рассуждение прошлой реплики: текст мысли не возвращается, подпись `thoughtSignature`
— обязательно (Gemini 3+: без неё вызов тулов — 4xx) — на первой части-вызове, без вызовов — на первой части текста.
Сэмплинг и предел ответа — `generationConfig` (имена полей — camelCase протокола).

Разборщик потока: SSE `data: {GenerateContentResponse}`; части `candidates[0].content.parts[]`: `text` (мысль —
`thought: true`), `thoughtSignature`, `functionCall` (приходит целиком — уходит наружу сразу); id вызова — свой, если
поставщик не дал (`responseId` + номер: сборка пар ищет ответ по id); финал — `finishReason`, маркера конца нет;
`usageMetadata` кумулятивна — последнее значение. Строки паспорта: `input` — `promptTokenCount` (включает кеш),
`cached_read` — `cachedContentTokenCount`, `output` — `candidatesTokenCount`, `reasoning` — `thoughtsTokenCount`."""
import base64
import json

from modules.inference.providers.errors import StreamBodyError
from modules.inference.providers.families import family
from modules.inference.providers.families.openai_chat import FIELD_CONTENT, FIELD_THINKING

IMAGE_TYPES = frozenset(('image/png', 'image/jpeg', 'image/webp', 'image/heic', 'image/heif'))
ROLE_TOOL = 'tool'
#: Поля сэмплинга сборки → поля `generationConfig`.
SAMPLING_FIELDS = {'temperature': 'temperature', 'top_p': 'topP', 'top_k': 'topK',
                   'presence_penalty': 'presencePenalty', 'frequency_penalty': 'frequencyPenalty'}
USAGE_PATHS = (('input', 'promptTokenCount'), ('cached_read', 'cachedContentTokenCount'),
               ('output', 'candidatesTokenCount'), ('reasoning', 'thoughtsTokenCount'))


def _dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _parts(content):
    if isinstance(content, str):
        return [{'text': content}] if content else []
    out = []
    for part in content:
        if part['type'] == 'text':
            if part['text']:
                out.append({'text': part['text']})
        else:
            out.append({'inlineData': {'mimeType': part['media_type'],
                                       'data': base64.b64encode(part['data']).decode('ascii')}})
    return out


def _tool_text(content):
    if not isinstance(content, str):
        raise TypeError('ответ тула для Gemini — строка: вложения переносит общая сборка '
                        '(tool_result_attachments = False), а пришли части')
    return content


def _model(item):
    parts = _parts(item.get('content', ''))
    calls = []
    for call in item.get('tool_calls') or ():
        calls.append({'functionCall': {'name': call['name'], 'args': call.get('arguments') or {}, 'id': call['id']}})
    signature = item.get('reasoning_signature')
    if signature:
        target = calls[0] if calls else (parts[0] if parts else None)
        if target is not None:
            target['thoughtSignature'] = signature
    return parts + calls


def _contents(items):
    names = {}
    out = []
    for item in items:
        role = item['role']
        if role == 'assistant':
            for call in item.get('tool_calls') or ():
                names[call['id']] = call['name']
            out.append({'role': 'model', 'parts': _model(item)})
            continue
        if role == ROLE_TOOL:
            text = _tool_text(item.get('content', ''))
            call_id = item['tool_call_id']
            if call_id not in names:
                raise TypeError(f'результат тула без вызова в истории (id {call_id!r}): Gemini сводит пару по имени')
            blocks = [{'functionResponse': {'name': names[call_id], 'id': call_id,
                                            'response': {'error' if item.get('is_error') else 'result': text}}}]
        elif role == 'user':
            blocks = _parts(item.get('content', ''))
        else:
            raise TypeError(f'реплика роли «{role}» — Gemini принимает system только полем systemInstruction')
        if out and out[-1]['role'] == 'user':
            out[-1]['parts'].extend(blocks)
        else:
            out.append({'role': 'user', 'parts': blocks})
    return out


def serialize(request, quirks):
    """Нейтральный запрос сборщика → тело запроса Gemini (строка JSON); модель — в адресе."""
    body = {}
    if request.get('system'):
        body['systemInstruction'] = {'parts': [{'text': request['system']}]}
    body['contents'] = _contents(request.get('messages', ()))
    if request.get('tools'):
        body['tools'] = [{'functionDeclarations': [{'name': tool['name'], 'description': tool['description'],
                                                    'parameters': tool['parameters']} for tool in request['tools']]}]
    config = {}
    for name, value in (request.get('sampling') or {}).items():
        if name not in SAMPLING_FIELDS:
            raise ValueError(f'поле сэмплинга «{name}» Gemini не принимает (белый список диалекта его пропустил)')
        config[SAMPLING_FIELDS[name]] = value
    if request.get('max_tokens') is not None:
        config['maxOutputTokens'] = request['max_tokens']
    if config:
        body['generationConfig'] = config
    return _dumps(body)


def usage_rows(usage):
    rows = {}
    for row, key in USAGE_PATHS:
        value = usage.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            rows[row] = value
    return rows


class _Reader:
    """Части ответа → события; свой id вызова, если поставщик не дал."""

    def __init__(self):
        self.calls = 0
        self.blocked = False

    def events(self, response):
        if 'error' in response:
            raise StreamBodyError(_dumps(response['error']))
        out = []
        candidates = response.get('candidates') or ()
        candidate = candidates[0] if candidates and isinstance(candidates[0], dict) else {}
        for part in (candidate.get('content') or {}).get('parts') or ():
            if not isinstance(part, dict):
                continue
            if isinstance(part.get('text'), str) and part['text']:
                field = FIELD_THINKING if part.get('thought') else FIELD_CONTENT
                out.append({'kind': 'text', 'field': field, 'text': part['text']})
            if part.get('thoughtSignature'):
                out.append({'kind': 'signature', 'value': part['thoughtSignature']})
            call = part.get('functionCall')
            if isinstance(call, dict):
                self.calls += 1
                call_id = call.get('id') or f'{response.get("responseId") or "gemini"}_{self.calls}'
                arguments = call.get('args') if isinstance(call.get('args'), dict) else None
                if arguments is None:
                    out.append({'kind': 'tool_call_raw', 'name': call.get('name', ''),
                                'arguments_text': _dumps(call.get('args'))})
                else:
                    out.append({'kind': 'tool_call', 'id': call_id, 'name': call.get('name', ''),
                                'arguments': arguments})
        reason = candidate.get('finishReason')
        feedback = response.get('promptFeedback') or {}
        if feedback.get('blockReason'):
            self.blocked = True
            reason = feedback['blockReason']
        elif reason in ('SAFETY', 'RECITATION', 'BLOCKLIST', 'PROHIBITED_CONTENT', 'SPII', 'IMAGE_SAFETY',
                        'IMAGE_PROHIBITED_CONTENT', 'IMAGE_RECITATION'):
            self.blocked = True
        return out, reason


class StreamParser:
    """Разбор потока SSE построчно; конец — по `finishReason` и концу тела (маркера конца у Gemini нет)."""

    def __init__(self, wire):
        self._data = []
        self._reader = _Reader()
        self.reported_model = None
        self._finish = None
        self._usage = None
        self.done = False
        self._closed = False

    def feed(self, line):
        line = line.rstrip('\r\n')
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
        if self._finish is None:
            raise ConnectionResetError('поток провайдера оборвался до finishReason')
        return events + [{'kind': 'finish', 'reason': self._finish, 'usage': self._usage,
                          'blocked': self._reader.blocked}]

    def _dispatch(self):
        if not self._data:
            return []
        data = '\n'.join(self._data)
        self._data = []
        try:
            response = json.loads(data)
        except ValueError:
            raise ConnectionResetError(f'поток провайдера: битое событие ({data[:92]!r})') from None
        if not isinstance(response, dict):
            raise ConnectionResetError('поток провайдера: событие — не объект')
        self.reported_model = response.get('modelVersion') or self.reported_model
        events, finish = self._reader.events(response)
        if isinstance(response.get('usageMetadata'), dict):
            self._usage = usage_rows(response['usageMetadata'])
        if finish:
            self._finish = finish
        return events


def parse_whole(text):
    try:
        response = json.loads(text)
    except ValueError:
        raise ConnectionResetError(f'ответ провайдера — не JSON ({text[:92]!r})') from None
    if not isinstance(response, dict):
        raise ConnectionResetError('ответ провайдера — не объект')
    reader = _Reader()
    events, finish = reader.events(response)
    usage = usage_rows(response['usageMetadata']) if isinstance(response.get('usageMetadata'), dict) else None
    return events + [{'kind': 'finish', 'reported_model': response.get('modelVersion'),
                      'reason': finish or 'STOP', 'usage': usage, 'blocked': reader.blocked}]


class GeminiFamily(family.Family):
    """`generateContent` / `streamGenerateContent?alt=sse`: модель в адресе, ключ заголовком."""
    name = 'GEMINI'
    native_types = IMAGE_TYPES
    tool_result_attachments = False

    def serialize(self, request, quirks):
        return serialize(request, quirks)

    def chat_url(self, base_url, model, streaming):
        root = f'{base_url.rstrip("/")}/models/{model}'
        return root + (':streamGenerateContent?alt=sse' if streaming else ':generateContent')

    def request_headers(self, streaming, token, wire, *, url, body, now):
        headers = {'Content-Type': 'application/json', 'Accept': 'text/event-stream' if streaming
                   else 'application/json'}
        if token:
            headers['x-goog-api-key'] = token
        return headers

    def catalog_headers(self, token, wire, *, url=None, now=None):
        headers = {'Accept': 'application/json'}
        if token:
            headers['x-goog-api-key'] = token
        return headers

    def parser(self, wire):
        return StreamParser(wire)

    def parse_whole(self, text):
        return parse_whole(text)
