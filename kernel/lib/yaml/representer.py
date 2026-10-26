# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Представитель: значения Python → граф узлов со стилями. Стиль скаляра — функция значения и схемы, не случая
(требование стабильного вывода, Г2): одна и та же структура всегда даёт одни и те же узлы, а чтение той же схемой
возвращает то же значение.

Общие ссылки (один и тот же список под двумя ключами) пишутся полностью — без якорей: равные структуры дают равный
текст, как бы они ни были собраны. Цикл (список внутри себя) — ошибка; глубина и число узлов — под потолками."""

__all__ = ('Representer', 'plain_allowed', 'quote_double', 'quote_single', 'tag_text')

import datetime

from kernel.lib import base_codecs
from kernel.lib.yaml import schema as sc
from kernel.lib.yaml.composer import MappingNode, ScalarNode, SequenceNode
from kernel.lib.yaml.constructor import Tagged
from kernel.lib.yaml.errors import YamlError, YamlLimitError
from kernel.lib.yaml.limits import MAX_DEPTH, MAX_NODES
from kernel.lib.yaml.parser import CORE_PREFIX
from kernel.lib.yaml.scanner import DOUBLE, LITERAL, PLAIN, SINGLE

_INDICATORS = frozenset('-?:,[]{}#&*!|>\'"%@`')
_FLOW_INDICATORS = frozenset(',[]{}')
#: Символы, которые пишутся только экранированием в двойных кавычках: управляющие, переводы строк вне `\n`
#: (они не переживают чтение), метка порядка байт.
_SPECIAL = frozenset(chr(code) for code in range(0x20) if code not in (0x09, 0x0A)) | frozenset(
    '\x7f\x85  ﻿') | frozenset(chr(code) for code in range(0x80, 0xA0))
_ESCAPE_NAMES = {'\0': '0', '\x07': 'a', '\x08': 'b', '\t': 't', '\n': 'n', '\x0b': 'v', '\x0c': 'f', '\r': 'r',
                 '\x1b': 'e', '"': '"', '\\': '\\', '\x85': 'N', '\xa0': '_', ' ': 'L', ' ': 'P'}
_TAG_SAFE = frozenset('0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-#;/?:@&=+$_.~*\'()%')


def _special(text):
    return any(ch in _SPECIAL or '\ud800' <= ch <= '\udfff' for ch in text)


def plain_allowed(text, schema, *, flow=False):
    """Строка пишется простым скаляром: однострочная, читается той же схемой строкой, ни индикатора в начале, ни
    `: `, ` #`, пробелов по краям; в flow — ещё и без индикаторов flow."""
    if not text or '\n' in text or '\t' in text or _special(text):
        return False      # таб в простом скаляре спека пускает, libyaml и PyYAML — нет: пишем в кавычках
    if text[0] == ' ' or text[-1] == ' ':
        return False
    head = text[0]
    if head in _INDICATORS:
        if head not in '-?:' or len(text) == 1 or text[1] in ' \t' or (flow and text[1] in _FLOW_INDICATORS):
            return False
    if text.startswith(('---', '...')):
        return False
    if ': ' in text or text.endswith(':') or ' #' in text:
        return False
    if flow and any(ch in _FLOW_INDICATORS for ch in text):
        return False
    try:
        return schema.resolve(text) == sc.STR
    except ValueError:
        return False


def quote_double(text):
    out = ['"']
    for ch in text:
        if ch in _ESCAPE_NAMES:
            out.append('\\' + _ESCAPE_NAMES[ch])
        elif ch in _SPECIAL or '\ud800' <= ch <= '\udfff':
            code = ord(ch)
            out.append(f'\\x{code:02X}' if code <= 0xFF else f'\\u{code:04X}')
        else:
            out.append(ch)
    out.append('"')
    return ''.join(out)


def quote_single(text):
    return "'" + text.replace("'", "''") + "'"


def tag_text(tag):
    """Тег, как он пишется: ядерный — `!!x`, локальный — `!x`, прочий — `!<…>`."""
    if tag.startswith(CORE_PREFIX) and tag[len(CORE_PREFIX):] and all(ch in _TAG_SAFE for ch in
                                                                       tag[len(CORE_PREFIX):]):
        return '!!' + tag[len(CORE_PREFIX):]
    if tag.startswith('!') and len(tag) > 1 and all(ch in _TAG_SAFE for ch in tag[1:]):
        return tag
    return '!<' + tag + '>'


def _literal_allowed(text):
    """Блок-литерал выражает многострочную строку без потерь, если в ней нет символов, которые чтение переписало
    бы (`\\r`, управляющие): отступы, пробелы и табы внутри строк литерал хранит как есть."""
    return '\n' in text and not _special(text)


class Representer:
    def __init__(self, schema, *, sort_keys=False):
        self.schema = schema
        self.sort_keys = sort_keys
        self.count = 0

    def error(self, message):
        raise YamlError(message, 0, 0, 'represent')

    def represent(self, value):
        self.count = 0
        return self._node(value, 0, set())

    def _node(self, value, depth, path):
        self.count += 1
        if self.count > MAX_NODES:
            raise YamlLimitError(f'значение больше {MAX_NODES} узлов')
        if depth > MAX_DEPTH:
            raise YamlLimitError(f'вложенность значения глубже {MAX_DEPTH} уровней')
        if isinstance(value, Tagged):
            return self._tagged(value, depth, path)
        if isinstance(value, (dict, list, tuple, set, frozenset)):
            if id(value) in path:
                self.error(f'значение {type(value).__name__} содержит само себя (цикл): YAML без якорей не выражает')
            path.add(id(value))
            try:
                if isinstance(value, dict):
                    return self._mapping(None, value.items(), depth, path)
                if isinstance(value, (set, frozenset)):
                    if not self.schema.knows(sc.SET):
                        self.error(f'множество не выражается в схеме {self.schema.name}')
                    return self._mapping(sc.SET, ((item, None) for item in self._sorted(value)), depth, path)
                node = SequenceNode(None, not value, None)
                node.items = [self._node(item, depth + 1, path) for item in value]
                return node
            finally:
                path.discard(id(value))
        return self._scalar(value)

    def _sorted(self, items):
        items = list(items)
        try:
            return sorted(items)
        except TypeError:
            return sorted(items, key=lambda item: (type(item).__name__, repr(item)))

    def _mapping(self, tag, items, depth, path):
        items = list(items)
        if self.sort_keys and tag is None:
            try:
                order = sorted(range(len(items)), key=lambda index: items[index][0])
            except TypeError:
                order = sorted(range(len(items)), key=lambda index: (type(items[index][0]).__name__,
                                                                      repr(items[index][0])))
            items = [items[index] for index in order]
        node = MappingNode(tag, not items, None)
        node.pairs = [(self._node(key, depth + 1, path), self._node(item, depth + 1, path)) for key, item in items]
        return node

    def _tagged(self, value, depth, path):
        inner = value.value
        if isinstance(inner, str):
            return ScalarNode(value.tag, inner, self.string_style(inner, tagged=True), None, None)
        if isinstance(inner, (dict, list, tuple)):
            node = self._node(inner, depth, path)
            node.tag = value.tag
            return node
        self.error(f'значение Tagged — строка, список или словарь, а не {type(inner).__name__}')

    def string_style(self, text, *, tagged=False):
        if tagged and text == '':
            return SINGLE
        if plain_allowed(text, self.schema) or (tagged and plain_allowed(text, sc.SCHEMAS['failsafe'])):
            return PLAIN
        if _literal_allowed(text):
            return LITERAL
        if '\n' not in text and not _special(text):
            return SINGLE
        return DOUBLE

    def _scalar(self, value):
        if isinstance(value, str):
            return ScalarNode(None, value, self.string_style(value), None, None)
        if value is None or isinstance(value, (bool, int, float)):
            text = self.schema.write_scalar(value)
            if text is None:
                self.error(f'значение {value!r} не выражается в схеме {self.schema.name}')
            return ScalarNode(None, text, PLAIN, None, None)
        if isinstance(value, (bytes, bytearray, memoryview)):
            if not self.schema.knows(sc.BINARY):
                self.error(f'байты не выражаются в схеме {self.schema.name}')
            text = base_codecs.encode(bytes(value), 'base64', wrapcol=76)
            return ScalarNode(sc.BINARY, text + '\n' if '\n' in text else text, LITERAL if '\n' in text else PLAIN,
                              None, None)
        if isinstance(value, (datetime.date, datetime.datetime)):
            if not self.schema.knows(sc.TIMESTAMP):
                self.error(f'дата и время не выражаются в схеме {self.schema.name}')
            text = value.isoformat()
            implicit = self.schema.resolve(text) == sc.TIMESTAMP
            return ScalarNode(None if implicit else sc.TIMESTAMP, text, PLAIN, None, None)
        self.error(f'значение {type(value).__name__} не выражается в YAML')
