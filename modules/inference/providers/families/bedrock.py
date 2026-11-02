# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Семейство `BEDROCK` — Amazon Bedrock Converse (`/model/{модель}/converse-stream`; арх инференса §3, §8.2; ТЗ
семейств, этап Э6; решение владельца 02.11 — только Converse: единый вид для всех моделей Bedrock, без `InvokeModel`).
JSON здесь — чужой протокол (граница линтера `modules/inference/providers/`).

Доступ — токен провайдера: `КЛЮЧ:СЕКРЕТ` или `КЛЮЧ:СЕКРЕТ:СЕССИЯ` — пара ключей AWS, запрос подписывается SigV4
(`sigv4.py`; регион — из хоста `bedrock-runtime.<регион>.amazonaws.com`, служба `bedrock`); без двоеточия — ключ API
Bedrock (`Authorization: Bearer`).

Сериализатор: `system` — блоками текста; реплики — блоки `text`, `image` (формат + байты base64), `toolUse` у
ассистента, `toolResult` (с `status: error`) у пользователя; ответ тула несёт вложения (`tool_result_attachments =
True`); рассуждение прошлой реплики — блок `reasoningContent` с подписью первым (без подписи не шлётся); подряд идущие
результаты и реплики пользователя — один ход. Предел ответа и сэмплинг — `inferenceConfig`; тулы — `toolConfig`.

Разборщик потока: двоичные кадры eventstream (`eventstream.py`), событие — заголовок `:event-type`:
`contentBlockStart` (начало вызова: id и имя), `contentBlockDelta` (`text`, `reasoningContent.text` / `.signature`,
`toolUse.input` — кусок аргументов), `contentBlockStop` (готовый вызов), `messageStop` (`stopReason`), `metadata`
(usage — ПОСЛЕ `messageStop`: обрыв между ними — неполный поток, обрыв). Кадр `:message-type: exception` —
терминальная ошибка. Строки паспорта — как у Anthropic: `input` — весь вход вместе с кешем."""
import base64
import json

from modules.inference.providers.errors import StreamBodyError
from modules.inference.providers.families import eventstream, family, sigv4
from modules.inference.providers.families.openai_chat import FIELD_CONTENT, FIELD_THINKING, call_event

IMAGE_FORMATS = {'image/png': 'png', 'image/jpeg': 'jpeg', 'image/gif': 'gif', 'image/webp': 'webp'}
ROLE_TOOL = 'tool'
SERVICE = 'bedrock'
SAMPLING_FIELDS = {'temperature': 'temperature', 'top_p': 'topP'}
RUNTIME_HOST = 'bedrock-runtime.'
CONTROL_HOST = 'bedrock.'


def _dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _blocks(content):
    if isinstance(content, str):
        return [{'text': content}] if content else []
    out = []
    for part in content:
        if part['type'] == 'text':
            if part['text']:
                out.append({'text': part['text']})
        else:
            out.append({'image': {'format': IMAGE_FORMATS[part['media_type']],
                                  'source': {'bytes': base64.b64encode(part['data']).decode('ascii')}}})
    return out


def _assistant(item):
    blocks = []
    if item.get('reasoning') and item.get('reasoning_signature'):
        blocks.append({'reasoningContent': {'reasoningText': {'text': item['reasoning'],
                                                              'signature': item['reasoning_signature']}}})
    blocks.extend(_blocks(item.get('content', '')))
    for call in item.get('tool_calls') or ():
        blocks.append({'toolUse': {'toolUseId': call['id'], 'name': call['name'], 'input': call.get('arguments') or {}}})
    return blocks


def _messages(items):
    out = []
    for item in items:
        role = item['role']
        if role == 'assistant':
            out.append({'role': 'assistant', 'content': _assistant(item)})
            continue
        if role == ROLE_TOOL:
            result = {'toolUseId': item['tool_call_id'], 'content': _blocks(item.get('content', '')) or [{'text': ''}]}
            if item.get('is_error'):
                result['status'] = 'error'
            blocks = [{'toolResult': result}]
        elif role == 'user':
            blocks = _blocks(item.get('content', ''))
        else:
            raise TypeError(f'реплика роли «{role}» — Converse принимает system только полем')
        if out and out[-1]['role'] == 'user':
            out[-1]['content'].extend(blocks)
        else:
            out.append({'role': 'user', 'content': blocks})
    return out


def serialize(request, quirks):
    """Нейтральный запрос сборщика → тело Converse (строка JSON); модель — в адресе."""
    body = {'messages': _messages(request.get('messages', ()))}
    if request.get('system'):
        body['system'] = [{'text': request['system']}]
    config = {}
    if request.get('max_tokens') is not None:
        config['maxTokens'] = request['max_tokens']
    for name, value in (request.get('sampling') or {}).items():
        if name not in SAMPLING_FIELDS:
            raise ValueError(f'поле сэмплинга «{name}» Converse не принимает (белый список диалекта его пропустил)')
        config[SAMPLING_FIELDS[name]] = value
    if config:
        body['inferenceConfig'] = config
    if request.get('tools'):
        body['toolConfig'] = {'tools': [{'toolSpec': {'name': tool['name'], 'description': tool['description'],
                                                      'inputSchema': {'json': tool['parameters']}}}
                                        for tool in request['tools']]}
    return _dumps(body)


def usage_rows(usage):
    def number(key):
        value = usage.get(key)
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    fresh, read, written, output = (number('inputTokens'), number('cacheReadInputTokens'),
                                    number('cacheWriteInputTokens'), number('outputTokens'))
    rows = {}
    if fresh is not None:
        rows['input'] = fresh + (read or 0) + (written or 0)
    if read:
        rows['cached_read'] = read
    if written:
        rows['cache_write_5m'] = written
    if output is not None:
        rows['output'] = output
    return rows


def region_of(url):
    """Регион из хоста `bedrock-runtime.<регион>.amazonaws.com` (или `bedrock.<регион>…`)."""
    host = url.split('://', 1)[-1].split('/', 1)[0]
    for prefix in (RUNTIME_HOST, CONTROL_HOST):
        if host.startswith(prefix):
            return host[len(prefix):].split('.', 1)[0]
    raise ValueError(f'Bedrock: регион не виден по адресу {url!r} (ждётся bedrock-runtime.<регион>.amazonaws.com)')


def auth_headers(method, url, body, token, now):
    """Заголовки доступа: пара ключей AWS (`КЛЮЧ:СЕКРЕТ[:СЕССИЯ]`) — подпись SigV4; без двоеточия — ключ API (Bearer)."""
    if not token:
        return {}
    if ':' not in token:
        return {'Authorization': f'Bearer {token}'}
    parts = token.split(':', 2)
    if len(parts) < 2 or not parts[0] or not parts[1]:
        raise ValueError('Bedrock: токен — «КЛЮЧ:СЕКРЕТ[:СЕССИЯ]» или ключ API без двоеточий')
    return sigv4.sign(method, url, body, region_of(url), SERVICE, parts[0], parts[1],
                      parts[2] if len(parts) == 3 else '', now)


class StreamParser:
    """Разбор потока по кускам байтов: `feed(байты)` → события; `done` — пришёл `metadata` после `messageStop`."""

    def __init__(self, wire):
        self._reader = eventstream.Reader()
        self._calls = {}                # индекс блока → [id, имя, аргументы-текст]
        self._finish = None
        self._usage = None
        self.done = False
        self._closed = False

    def feed(self, piece):
        if self.done:
            return []
        events = []
        for headers, payload in self._reader.feed(piece):
            events.extend(self._event(headers, payload))
        return events

    def close(self):
        if self._closed:
            return []
        self._closed = True
        if not self.done:
            stage = 'до messageStop' if self._finish is None else 'между messageStop и metadata (usage потерян)'
            raise ConnectionResetError(f'поток провайдера оборвался {stage}')
        return [{'kind': 'finish', 'reason': self._finish, 'usage': self._usage}]

    def _event(self, headers, payload):
        if headers.get(':message-type') == 'exception' or headers.get(':message-type') == 'error':
            raise StreamBodyError(_dumps({'type': headers.get(':exception-type') or headers.get(':error-code'),
                                          'body': payload.decode('utf-8', errors='replace')}))
        try:
            data = json.loads(payload) if payload else {}
        except ValueError:
            raise ConnectionResetError(f'поток провайдера: битое событие ({payload[:92]!r})') from None
        kind = headers.get(':event-type')
        index = data.get('contentBlockIndex', 0)
        if kind == 'contentBlockStart':
            use = (data.get('start') or {}).get('toolUse')
            if isinstance(use, dict):
                self._calls[index] = [use.get('toolUseId', ''), use.get('name', ''), '']
        elif kind == 'contentBlockDelta':
            return self._delta(index, data.get('delta') or {})
        elif kind == 'contentBlockStop':
            entry = self._calls.pop(index, None)
            if entry is not None:
                return [call_event(*entry)]
        elif kind == 'messageStop':
            self._finish = data.get('stopReason') or 'end_turn'
        elif kind == 'metadata':
            if isinstance(data.get('usage'), dict):
                self._usage = usage_rows(data['usage'])
            if self._finish is not None:
                self.done = True
        return []

    def _delta(self, index, delta):
        if isinstance(delta.get('text'), str) and delta['text']:
            return [{'kind': 'text', 'field': FIELD_CONTENT, 'text': delta['text']}]
        reasoning = delta.get('reasoningContent')
        if isinstance(reasoning, dict):
            if reasoning.get('text'):
                return [{'kind': 'text', 'field': FIELD_THINKING, 'text': reasoning['text']}]
            if reasoning.get('signature'):
                return [{'kind': 'signature', 'value': reasoning['signature']}]
        use = delta.get('toolUse')
        if isinstance(use, dict) and index in self._calls:
            self._calls[index][2] += use.get('input') or ''
        return []


def parse_whole(text):
    try:
        body = json.loads(text)
    except ValueError:
        raise ConnectionResetError(f'ответ провайдера — не JSON ({text[:92]!r})') from None
    if not isinstance(body, dict):
        raise ConnectionResetError('ответ провайдера — не объект')
    if 'output' not in body and 'message' in body:
        raise StreamBodyError(_dumps(body))          # ошибка Bedrock — `{"message": "текст"}`
    events = []
    for block in ((body.get('output') or {}).get('message') or {}).get('content') or ():
        if not isinstance(block, dict):
            continue
        reasoning = (block.get('reasoningContent') or {}).get('reasoningText')
        if isinstance(reasoning, dict):
            if reasoning.get('text'):
                events.append({'kind': 'text', 'field': FIELD_THINKING, 'text': reasoning['text']})
            if reasoning.get('signature'):
                events.append({'kind': 'signature', 'value': reasoning['signature']})
        if isinstance(block.get('text'), str) and block['text']:
            events.append({'kind': 'text', 'field': FIELD_CONTENT, 'text': block['text']})
        use = block.get('toolUse')
        if isinstance(use, dict):
            events.append(call_event(use.get('toolUseId', ''), use.get('name', ''), _dumps(use.get('input') or {})))
    usage = usage_rows(body['usage']) if isinstance(body.get('usage'), dict) else None
    return events + [{'kind': 'finish', 'reason': body.get('stopReason') or 'end_turn', 'usage': usage}]


class BedrockFamily(family.Family):
    """Bedrock Converse: модель в адресе, подпись SigV4 или ключ API, поток — двоичные кадры eventstream."""
    name = 'BEDROCK'
    native_types = frozenset(IMAGE_FORMATS)
    tool_result_attachments = True
    requires_max_tokens = False
    reading = family.READ_BYTES

    def serialize(self, request, quirks):
        return serialize(request, quirks)

    def chat_url(self, base_url, model, streaming):
        return f'{base_url.rstrip("/")}/model/{sigv4.encode(model)}/' + ('converse-stream' if streaming
                                                                          else 'converse')

    def request_headers(self, streaming, token, wire, *, url, body, now):
        headers = {'Content-Type': 'application/json',
                   'Accept': 'application/vnd.amazon.eventstream' if streaming else 'application/json'}
        headers.update(auth_headers('POST', url, body.encode('utf-8'), token, now))
        return headers

    def catalog_headers(self, token, wire, *, url=None, now=None):
        return {'Accept': 'application/json', **auth_headers('GET', url, b'', token, now or 0.0)}

    def parser(self, wire):
        return StreamParser(wire)

    def parse_whole(self, text):
        return parse_whole(text)
