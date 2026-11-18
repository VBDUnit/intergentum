# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Блоки содержимого MCP (спека MCP «Server Features → Tools → Tool Result», «Resources»).

`ContentBlock` — база с реестром по полю `type`; наследники: `Text`, `Image`, `Audio`, `EmbeddedResource` (тело —
`text` или `blob` в base64), `ResourceLink` (только ссылка, без тела), `Unknown` (вид, которого либа не знает: сырой
объект целиком — модуль покажет его агенту текстом и доложит, а не потеряет). Новый вид — наследник с `TYPE` и
записью в `BLOCKS`.

Байты в протоколе — base64 (чужой формат: его требует спека); разбор строгий: мусор вместо base64 — ошибка, а не
«что-то раскодировалось». Переводы строк внутри base64 (так пишут некоторые серверы) допускаются.
"""
import base64
import binascii

from .errors import McpWireError


class ContentBlock:
    """База. `annotations` и `meta` (`_meta`) — как прислал собеседник (словари или `None`)."""

    TYPE = None
    __slots__ = ('annotations', 'meta')

    def __init__(self, annotations=None, meta=None):
        self.annotations = annotations
        self.meta = meta

    def to_obj(self):
        obj = {'type': self.TYPE}
        obj.update(self._fields())
        if self.annotations is not None:
            obj['annotations'] = self.annotations
        if self.meta is not None:
            obj['_meta'] = self.meta
        return obj

    def _fields(self):
        raise NotImplementedError

    def __eq__(self, other):
        return type(self) is type(other) and self.to_obj() == other.to_obj()

    def __repr__(self):
        return f'{type(self).__name__}({self._fields()!r})'

    @classmethod
    def from_obj(cls, obj):
        raise NotImplementedError


def _text(obj, key, required=True):
    value = obj.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, str):
        raise McpWireError(f'блок {obj.get("type")!r}: {key} — строка, получено {value!r}')
    return value


class Text(ContentBlock):
    TYPE = 'text'
    __slots__ = ('text',)

    def __init__(self, text, **extra):
        super().__init__(**extra)
        self.text = text

    def _fields(self):
        return {'text': self.text}

    @classmethod
    def from_obj(cls, obj):
        return cls(_text(obj, 'text'), annotations=obj.get('annotations'), meta=obj.get('_meta'))


class Image(ContentBlock):
    """`data` — base64 как пришло (раскодирует `decode_base64` по требованию: тело бывает мегабайтами)."""

    TYPE = 'image'
    __slots__ = ('data', 'mime_type')

    def __init__(self, data, mime_type, **extra):
        super().__init__(**extra)
        self.data = data
        self.mime_type = mime_type

    def _fields(self):
        return {'data': self.data, 'mimeType': self.mime_type}

    @classmethod
    def from_obj(cls, obj):
        return cls(_text(obj, 'data'), _text(obj, 'mimeType'), annotations=obj.get('annotations'),
                   meta=obj.get('_meta'))


class Audio(Image):
    TYPE = 'audio'
    __slots__ = ()


class EmbeddedResource(ContentBlock):
    """Ресурс внутри ответа: `uri`, `mime_type`, тело — `text` или `blob` (base64), ровно одно."""

    TYPE = 'resource'
    __slots__ = ('uri', 'mime_type', 'text', 'blob')

    def __init__(self, uri, mime_type=None, text=None, blob=None, **extra):
        super().__init__(**extra)
        if (text is None) == (blob is None):
            raise McpWireError('ресурс: ровно одно из text и blob')
        self.uri = uri
        self.mime_type = mime_type
        self.text = text
        self.blob = blob

    def _fields(self):
        resource = {'uri': self.uri}
        if self.mime_type is not None:
            resource['mimeType'] = self.mime_type
        if self.text is not None:
            resource['text'] = self.text
        else:
            resource['blob'] = self.blob
        return {'resource': resource}

    @classmethod
    def from_obj(cls, obj):
        resource = obj.get('resource')
        if not isinstance(resource, dict):
            raise McpWireError('блок resource: resource — объект')
        return cls(_text(resource, 'uri'), _text(resource, 'mimeType', False), _text(resource, 'text', False),
                   _text(resource, 'blob', False), annotations=obj.get('annotations'), meta=obj.get('_meta'))


class ResourceLink(ContentBlock):
    """Ссылка на ресурс без тела (2025-06-18): агент решит сам, тянуть ли его."""

    TYPE = 'resource_link'
    __slots__ = ('uri', 'name', 'title', 'description', 'mime_type', 'size')

    def __init__(self, uri, name, title=None, description=None, mime_type=None, size=None, **extra):
        super().__init__(**extra)
        self.uri = uri
        self.name = name
        self.title = title
        self.description = description
        self.mime_type = mime_type
        self.size = size

    def _fields(self):
        out = {'uri': self.uri, 'name': self.name}
        for key, value in (('title', self.title), ('description', self.description), ('mimeType', self.mime_type),
                           ('size', self.size)):
            if value is not None:
                out[key] = value
        return out

    @classmethod
    def from_obj(cls, obj):
        size = obj.get('size')
        if size is not None and (not isinstance(size, int) or isinstance(size, bool)):
            raise McpWireError(f'блок resource_link: size — целое, получено {size!r}')
        return cls(_text(obj, 'uri'), _text(obj, 'name', False) or '', _text(obj, 'title', False),
                   _text(obj, 'description', False), _text(obj, 'mimeType', False), size,
                   annotations=obj.get('annotations'), meta=obj.get('_meta'))


class Unknown(ContentBlock):
    """Вид блока, которого либа не знает (или битый блок знакомого вида): `raw` — объект как пришёл, `reason` —
    почему не разобран."""

    __slots__ = ('raw', 'reason')

    def __init__(self, raw, reason):
        super().__init__()
        self.raw = raw
        self.reason = reason

    def to_obj(self):
        return self.raw

    def _fields(self):
        return {'raw': self.raw}


BLOCKS = {cls.TYPE: cls for cls in (Text, Image, Audio, EmbeddedResource, ResourceLink)}


def block_from_obj(obj):
    """Объект JSON → блок. Незнакомый вид или битые поля — `Unknown` с причиной (разбор ответа не падает целиком)."""
    if not isinstance(obj, dict):
        return Unknown(obj, 'блок содержимого — не объект')
    cls = BLOCKS.get(obj.get('type'))
    if cls is None:
        return Unknown(obj, f'вид блока {obj.get("type")!r} либе неизвестен')
    try:
        return cls.from_obj(obj)
    except McpWireError as error:
        return Unknown(obj, str(error))


def blocks_from_list(items):
    if not isinstance(items, list):
        raise McpWireError(f'content — массив блоков, получено {type(items).__name__}')
    return tuple(block_from_obj(item) for item in items)


_WHITESPACE = bytes.maketrans(b'', b'')


def decoded_size(text):
    """Сколько байт даст base64-строка — до раскодирования (кэп проверяется, не тратя память на тело)."""
    length = sum(1 for ch in text if ch not in ' \t\r\n')
    padding = 2 if text.rstrip().endswith('==') else 1 if text.rstrip().endswith('=') else 0
    return length * 3 // 4 - padding


def decode_base64(text):
    """Строгий base64 (RFC 4648 §4) → байты; переводы строк и пробелы вокруг порций допускаются."""
    if not isinstance(text, str):
        raise McpWireError('base64 — строка')
    try:
        raw = text.encode('ascii').translate(_WHITESPACE, b' \t\r\n')
        return base64.b64decode(raw, validate=True)
    except (UnicodeEncodeError, binascii.Error) as error:
        raise McpWireError(f'не base64: {error}') from None


def encode_base64(data):
    return base64.b64encode(bytes(data)).decode('ascii')
