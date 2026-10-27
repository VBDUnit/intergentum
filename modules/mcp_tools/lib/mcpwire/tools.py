# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Возможности сервера в данных: тулы, ресурсы, промпты (спека MCP «Server Features»).

`ToolDescriptor` — тул из `tools/list`: имя, заголовок, описание, `inputSchema`, `outputSchema`, аннотации, `_meta`.
`CallResult` — ответ `tools/call`: блоки содержимого, `structuredContent`, `isError`. Страницы списков — с курсором
`nextCursor`; собирает страницы вызывающий (каждая — отдельный запрос).
"""
from .content import EmbeddedResource, _text as text_field, blocks_from_list
from .errors import McpWireError

TOOLS_LIST = 'tools/list'
TOOLS_CALL = 'tools/call'
RESOURCES_LIST = 'resources/list'
RESOURCES_READ = 'resources/read'
PROMPTS_LIST = 'prompts/list'
PROGRESS = 'notifications/progress'
LOG_MESSAGE = 'notifications/message'
TOOLS_LIST_CHANGED = 'notifications/tools/list_changed'
RESOURCES_LIST_CHANGED = 'notifications/resources/list_changed'
RESOURCES_UPDATED = 'notifications/resources/updated'
PROMPTS_LIST_CHANGED = 'notifications/prompts/list_changed'
ROOTS_LIST = 'roots/list'
ROOTS_LIST_CHANGED = 'notifications/roots/list_changed'
SAMPLING_CREATE = 'sampling/createMessage'
ELICITATION_CREATE = 'elicitation/create'
#: Аннотации тулов спеки 2025-03-26 (булевы подсказки сервера о природе тула).
ANNOTATION_HINTS = ('readOnlyHint', 'destructiveHint', 'idempotentHint', 'openWorldHint')


def _optional_text(obj, key):
    value = obj.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise McpWireError(f'{key} — строка, получено {value!r}')
    return value


class ToolDescriptor:
    __slots__ = ('name', 'title', 'description', 'input_schema', 'output_schema', 'annotations', 'meta', 'raw')

    def __init__(self, name, description='', input_schema=None, *, title=None, output_schema=None, annotations=None,
                 meta=None, raw=None):
        self.name = name
        self.title = title
        self.description = description
        self.input_schema = input_schema if input_schema is not None else {'type': 'object'}
        self.output_schema = output_schema
        self.annotations = annotations or {}
        self.meta = meta
        self.raw = raw

    @classmethod
    def from_obj(cls, obj):
        if not isinstance(obj, dict):
            raise McpWireError('тул — объект')
        name = obj.get('name')
        if not isinstance(name, str) or not name:
            raise McpWireError(f'имя тула — непустая строка, получено {name!r}')
        schema = obj.get('inputSchema')
        if schema is None:
            schema = {'type': 'object'}
        if not isinstance(schema, dict):
            raise McpWireError(f'тул {name!r}: inputSchema — объект')
        output = obj.get('outputSchema')
        if output is not None and not isinstance(output, dict):
            raise McpWireError(f'тул {name!r}: outputSchema — объект')
        annotations = obj.get('annotations')
        if annotations is not None and not isinstance(annotations, dict):
            raise McpWireError(f'тул {name!r}: annotations — объект')
        meta = obj.get('_meta')
        return cls(name, _optional_text(obj, 'description') or '', schema, title=_optional_text(obj, 'title'),
                   output_schema=output, annotations=annotations, meta=meta if isinstance(meta, dict) else None,
                   raw=obj)

    def hint(self, name):
        """Булева подсказка аннотаций: `True` / `False` / `None` (сервер не сказал)."""
        value = self.annotations.get(name)
        return value if isinstance(value, bool) else None

    def __repr__(self):
        return f'ToolDescriptor({self.name!r})'


def _page(result, key):
    if not isinstance(result, dict):
        raise McpWireError('ответ списка — объект')
    items = result.get(key)
    if not isinstance(items, list):
        raise McpWireError(f'в ответе нет массива {key!r}')
    cursor = result.get('nextCursor')
    if cursor is not None and not isinstance(cursor, str):
        raise McpWireError('nextCursor — строка')
    return items, cursor or None


def tools_page(result):
    """Ответ `tools/list` → (кортеж `ToolDescriptor`, курсор следующей страницы или `None`)."""
    items, cursor = _page(result, 'tools')
    return tuple(ToolDescriptor.from_obj(item) for item in items), cursor


def named_page(result, key):
    """Ответ `resources/list` (`resources`) или `prompts/list` (`prompts`) → (кортеж словарей с `name`, курсор).
    Записи без строкового `name` (или `uri` у ресурса) отбрасываются — их нечем назвать агенту."""
    items, cursor = _page(result, key)
    out = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = item.get('name')
        if not isinstance(name, str) or not name:
            name = item.get('uri') if key == 'resources' else None
        if isinstance(name, str) and name:
            out.append(dict(item, name=name))
    return tuple(out), cursor


def read_contents(result):
    """Ответ `resources/read` → кортеж `EmbeddedResource` (у каждой части — `uri`, `mimeType`, `text` или `blob`)."""
    if not isinstance(result, dict) or not isinstance(result.get('contents'), list):
        raise McpWireError('ответ resources/read: contents — список')
    out = []
    for item in result['contents']:
        if not isinstance(item, dict):
            raise McpWireError('ответ resources/read: часть — объект')
        out.append(EmbeddedResource(text_field(item, 'uri'), text_field(item, 'mimeType', False),
                                    text_field(item, 'text', False), text_field(item, 'blob', False),
                                    meta=item.get('_meta')))
    return tuple(out)


def list_params(cursor=None):
    return {'cursor': cursor} if cursor else None


def call_params(name, arguments, *, progress_token=None, meta=None):
    params = {'name': name, 'arguments': arguments}
    extra = dict(meta or {})
    if progress_token is not None:
        extra['progressToken'] = progress_token
    if extra:
        params['_meta'] = extra
    return params


class CallResult:
    __slots__ = ('content', 'structured', 'is_error', 'meta')

    def __init__(self, content, structured=None, is_error=False, meta=None):
        self.content = content
        self.structured = structured
        self.is_error = is_error
        self.meta = meta

    @classmethod
    def from_obj(cls, result):
        if not isinstance(result, dict):
            raise McpWireError('ответ tools/call — объект')
        content = blocks_from_list(result.get('content', []))
        structured = result.get('structuredContent')
        if structured is not None and not isinstance(structured, dict):
            raise McpWireError('structuredContent — объект')
        is_error = result.get('isError', False)
        if not isinstance(is_error, bool):
            raise McpWireError('isError — булево')
        meta = result.get('_meta')
        return cls(content, structured, is_error, meta if isinstance(meta, dict) else None)


class Progress:
    """Уведомление о прогрессе: токен, сколько сделано, сколько всего (или `None`), сообщение (2025-03-26)."""

    __slots__ = ('token', 'progress', 'total', 'message')

    def __init__(self, token, progress, total=None, message=None):
        self.token = token
        self.progress = progress
        self.total = total
        self.message = message

    @classmethod
    def from_params(cls, params):
        params = params or {}
        token = params.get('progressToken')
        if not isinstance(token, (str, int)) or isinstance(token, bool):
            raise McpWireError('progressToken — строка или целое')
        progress, total = params.get('progress'), params.get('total')
        for key, value in (('progress', progress), ('total', total)):
            if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))):
                raise McpWireError(f'{key} — число')
        if progress is None:
            raise McpWireError('нет progress')
        message = params.get('message')
        return cls(token, progress, total, message if isinstance(message, str) else None)
