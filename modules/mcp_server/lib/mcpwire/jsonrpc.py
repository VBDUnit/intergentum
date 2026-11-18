# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сообщения JSON-RPC 2.0 в смысле MCP (спека MCP «Base Protocol → Messages»).

Четыре вида: запрос (`id` + `method`), уведомление (`method` без `id`), ответ (`id` + `result`), ответ-ошибка (`id` +
`error`). MCP строже JSON-RPC: `id` запроса — строка или целое, не `null`; `params` — объект. Ответ-ошибка на нечитаемое
сообщение несёт `id: null` — единственное место, где `null` законен.

JSON — граница чужого протокола: текст разбирается строго (без `NaN`/`Infinity`, без мусора за объектом), пишется
компактно, UTF-8 без экранирования не-ASCII. Глубина вложенности — потолок разбора: интерпретатор рекурсивный, и
сообщение-бомба `[[[[…]]]]` иначе обрушило бы читателя `RecursionError`.
"""
import json

from .errors import INVALID_PARAMS, INVALID_REQUEST, PARSE_ERROR, MessageError

VERSION = '2.0'
#: Потолок вложенности JSON сообщения: схемы реальных серверов — десяток уровней; сто — с запасом на любую законную
#: структуру и далеко до предела рекурсии интерпретатора (1000).
MAX_DEPTH = 100


class JsonRpcMessage:
    """База сообщений. `to_obj()` — словарь для JSON; `encode()` — байты UTF-8 без перевода строки."""

    __slots__ = ()

    def to_obj(self):
        raise NotImplementedError

    def encode(self):
        return encode_json(self.to_obj())

    def __eq__(self, other):
        return type(self) is type(other) and self.to_obj() == other.to_obj()

    def __repr__(self):
        return f'{type(self).__name__}({self.to_obj()!r})'


class Request(JsonRpcMessage):
    __slots__ = ('id', 'method', 'params')

    def __init__(self, id, method, params=None):
        self.id = id
        self.method = method
        self.params = params

    def to_obj(self):
        obj = {'jsonrpc': VERSION, 'id': self.id, 'method': self.method}
        if self.params is not None:
            obj['params'] = self.params
        return obj


class Notification(JsonRpcMessage):
    __slots__ = ('method', 'params')

    def __init__(self, method, params=None):
        self.method = method
        self.params = params

    def to_obj(self):
        obj = {'jsonrpc': VERSION, 'method': self.method}
        if self.params is not None:
            obj['params'] = self.params
        return obj


class Response(JsonRpcMessage):
    __slots__ = ('id', 'result')

    def __init__(self, id, result):
        self.id = id
        self.result = result

    def to_obj(self):
        return {'jsonrpc': VERSION, 'id': self.id, 'result': self.result}


class ErrorResponse(JsonRpcMessage):
    __slots__ = ('id', 'code', 'message', 'data')

    def __init__(self, id, code, message, data=None):
        self.id = id
        self.code = code
        self.message = message
        self.data = data

    def to_obj(self):
        error = {'code': self.code, 'message': self.message}
        if self.data is not None:
            error['data'] = self.data
        return {'jsonrpc': VERSION, 'id': self.id, 'error': error}


def encode_json(obj):
    """Компактный JSON в UTF-8; `NaN`/`Infinity` в протоколе не бывает — отказ, а не нестандартный текст."""
    try:
        return json.dumps(obj, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
    except (TypeError, ValueError) as error:
        raise MessageError(f'значение не записывается в JSON: {error}', INVALID_PARAMS) from None


def _no_constant(name):
    raise ValueError(f'{name} в JSON не бывает')


def _depth(value):
    """Глубина вложенности без рекурсии (проверка после разбора: ниже потолка интерпретатора разбор пройдёт сам)."""
    deepest = 0
    stack = [(value, 1)]
    while stack:
        item, level = stack.pop()
        if isinstance(item, dict):
            deepest = max(deepest, level)
            stack.extend((child, level + 1) for child in item.values())
        elif isinstance(item, list):
            deepest = max(deepest, level)
            stack.extend((child, level + 1) for child in item)
    return deepest


def decode_json(data):
    """Байты или текст → значение JSON. Битый текст, `NaN`, слишком глубокая вложенность → `MessageError(-32700)`."""
    if isinstance(data, (bytes, bytearray, memoryview)):
        try:
            data = bytes(data).decode('utf-8')
        except UnicodeDecodeError as error:
            raise MessageError(f'не UTF-8: {error}', PARSE_ERROR) from None
    try:
        value = json.loads(data, parse_constant=_no_constant)
    except RecursionError:
        raise MessageError(f'вложенность JSON глубже {MAX_DEPTH}', PARSE_ERROR) from None
    except ValueError as error:
        raise MessageError(f'не JSON: {error}', PARSE_ERROR) from None
    if _depth(value) > MAX_DEPTH:
        raise MessageError(f'вложенность JSON глубже {MAX_DEPTH}', PARSE_ERROR)
    return value


def _valid_id(value):
    return isinstance(value, str) or (isinstance(value, int) and not isinstance(value, bool))


def message_from_obj(obj):
    """Словарь JSON → сообщение. Не JSON-RPC 2.0 → `MessageError(-32600)` (у запроса с битым `params` — `-32602`)."""
    if not isinstance(obj, dict):
        raise MessageError('сообщение JSON-RPC — объект')
    if obj.get('jsonrpc') != VERSION:
        raise MessageError(f'jsonrpc — "{VERSION}", получено {obj.get("jsonrpc")!r}')
    if 'method' in obj:
        method = obj['method']
        if not isinstance(method, str) or not method:
            raise MessageError('method — непустая строка')
        params = obj.get('params')
        if params is not None and not isinstance(params, dict):
            raise MessageError('params в MCP — объект', INVALID_PARAMS)
        if 'id' not in obj:
            return Notification(method, params)
        if not _valid_id(obj['id']):
            raise MessageError(f'id запроса — строка или целое, получено {obj["id"]!r}')
        return Request(obj['id'], method, params)
    if 'id' not in obj:
        raise MessageError('ни method, ни id: не запрос и не ответ')
    message_id = obj['id']
    if message_id is not None and not _valid_id(message_id):
        raise MessageError(f'id ответа — строка, целое или null, получено {message_id!r}')
    if 'error' in obj:
        if 'result' in obj:
            raise MessageError('в ответе и result, и error')
        error = obj['error']
        if not isinstance(error, dict) or not isinstance(error.get('code'), int) or isinstance(error.get('code'), bool):
            raise MessageError('error — объект с целым code')
        message = error.get('message')
        return ErrorResponse(message_id, error['code'], message if isinstance(message, str) else '', error.get('data'))
    if 'result' not in obj:
        raise MessageError('в ответе нет ни result, ни error')
    if message_id is None:
        raise MessageError('id успешного ответа не бывает null')
    return Response(message_id, obj['result'])


def decode_messages(data, *, batches=True):
    """Текст одного кадра → кортеж сообщений: объект — одно, массив — пачка (только если версия их знает, `batches`)."""
    value = decode_json(data)
    if isinstance(value, list):
        if not batches:
            raise MessageError('пачки сообщений в этой версии протокола нет')
        if not value:
            raise MessageError('пустая пачка')
        return tuple(message_from_obj(item) for item in value)
    return (message_from_obj(value),)


def encode_batch(messages):
    """Пачка сообщений — массив JSON."""
    return encode_json([message.to_obj() for message in messages])
