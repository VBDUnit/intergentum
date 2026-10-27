# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Конструктор (§3.2.1): граф узлов → значения Python — `dict`, `list`, `str`, `int`, `float`, `bool`, `None`,
`bytes` (`!!binary`), `date`/`datetime` (`!!timestamp`), `set` (`!!set`), упорядоченный `dict` (`!!omap`), список
пар-кортежей (`!!pairs`). Незнакомый тег — `Tagged(tag, value)`: объектов Python по тегам не создаётся никогда.

Обход без рекурсии (стек), узел под якорем строится один раз — ссылки на него дают тот же объект. Ключ слияния `<<`
(одиночное отображение или список) — в схемах, которые его понимают: свои ключи сильнее слитых, из списка — раньше
стоящий сильнее. Повтор ключа в отображении — ошибка с местом (спека запрещает; молча брать последний — нет)."""

__all__ = ('Tagged', 'Constructor')

from kernel.lib import base_codecs
from kernel.lib.yaml import schema as sc
from kernel.lib.yaml.composer import MappingNode, ScalarNode, SequenceNode, target
from kernel.lib.yaml.errors import YamlError
from kernel.lib.yaml.scanner import PLAIN


class Tagged:
    """Значение с незнакомым тегом (`!Ref x`, `!secret y`, `!<tag:example.com,2026:t> …`): тег — как разрешён
    директивами (`!Ref`, `tag:example.com,2026:t`), значение — строка, список или словарь без догадок о типах внутри
    скаляра. `dump` пишет его обратно тем же тегом."""

    __slots__ = ('tag', 'value')

    def __init__(self, tag, value):
        if not isinstance(tag, str) or not tag:
            raise TypeError('тег Tagged — непустая строка')
        self.tag = tag
        self.value = value

    def __eq__(self, other):
        return isinstance(other, Tagged) and self.tag == other.tag and self.value == other.value

    def __hash__(self):
        return hash((self.tag, _frozen(self.value)))

    def __repr__(self):
        return f'Tagged({self.tag!r}, {self.value!r})'


def _frozen(value):
    if isinstance(value, list):
        return tuple(_frozen(item) for item in value)
    if isinstance(value, dict):
        return tuple((key, _frozen(item)) for key, item in value.items())
    return value


def _key(value):
    """Ключ отображения: список — кортеж (сложный ключ `? [a, b]`), словарь — ошибка (в Python не ключ)."""
    if isinstance(value, list):
        return tuple(_key(item) for item in value)
    if isinstance(value, (dict, set)):
        raise TypeError('отображение ключом отображения в Python не выражается')
    hash(value)
    return value


class Constructor:
    def __init__(self, schema, source):
        self.schema = schema
        self.source = source

    def error(self, message, node):
        line, column = self.source.locate(node.start)
        raise YamlError(message, line, column, 'construct')

    def construct(self, root):
        memo = {}
        stack = [(root, False)]
        while stack:
            node, ready = stack.pop()
            node = target(node)
            if id(node) in memo:
                continue
            if isinstance(node, ScalarNode):
                memo[id(node)] = self._scalar(node)
                continue
            if not ready:
                stack.append((node, True))
                children = node.items if isinstance(node, SequenceNode) else [part for pair in node.pairs
                                                                               for part in pair]
                for child in reversed(children):
                    if id(target(child)) not in memo:
                        stack.append((child, False))
                continue
            memo[id(node)] = (self._sequence(node, memo) if isinstance(node, SequenceNode)
                              else self._mapping(node, memo))
        return memo[id(target(root))]

    # --- теги ---

    def tag_of(self, node):
        """Тег узла после разрешения: явный — как есть, `!` — строка/список/словарь, без тега — по схеме."""
        tag = node.tag
        if isinstance(node, ScalarNode):
            if tag is None:
                if node.style != PLAIN:
                    return sc.STR
                if node.value == '':
                    return self.schema.empty
                try:
                    return self.schema.resolve(node.value)
                except ValueError as error:
                    self.error(str(error), node)
            return sc.STR if tag == '!' else tag
        if tag is None or tag == '!':
            return sc.SEQ if isinstance(node, SequenceNode) else sc.MAP
        return tag

    def _scalar(self, node):
        tag = self.tag_of(node)
        text = node.value
        if not self.schema.knows(tag):
            return Tagged(tag, text)
        try:
            if tag == sc.BINARY:
                return base_codecs.decode(''.join(text.split()), 'base64')
            if tag == sc.TIMESTAMP:
                return sc.parse_timestamp(text.strip())
            if tag == sc.MERGE:
                return '<<'
            if tag in (sc.SEQ, sc.MAP, sc.SET, sc.OMAP, sc.PAIRS):
                self.error(f'тег {tag} у скаляра', node)
            return self.schema.scalar(tag, text)
        except (ValueError, base_codecs.BaseDecodeError) as error:
            self.error(f'скаляр с тегом {tag}: {error}', node)

    def _sequence(self, node, memo):
        tag = self.tag_of(node)
        items = [memo[id(target(item))] for item in node.items]
        if not self.schema.knows(tag):
            return Tagged(tag, items)
        if tag == sc.SEQ:
            return items
        if tag in (sc.OMAP, sc.PAIRS):
            pairs = []
            for item, value in zip(node.items, items):
                if not isinstance(target(item), MappingNode) or len(value) != 1:
                    self.error(f'элемент {tag} — отображение из одной пары', target(item))
                pairs.append(next(iter(value.items())))
            if tag == sc.PAIRS:
                return pairs
            out = {}
            for (key, value), item in zip(pairs, node.items):
                if key in out:
                    self.error(f'ключ «{key}» в !!omap повторяется', target(item))
                out[key] = value
            return out
        self.error(f'тег {tag} у списка', node)

    def _mapping(self, node, memo):
        tag = self.tag_of(node)
        merged = {}
        own = {}
        for key_node, value_node in node.pairs:
            key_target = target(key_node)
            value = memo[id(target(value_node))]
            if self.schema.merge and isinstance(key_target, ScalarNode) and self.tag_of(key_target) == sc.MERGE:
                self._merge(merged, value_node, value)
                continue
            try:
                key = _key(memo[id(key_target)])
            except TypeError as error:
                self.error(str(error), key_target)
            if key in own:
                self.error(f'ключ «{key}» повторяется', key_target)
            own[key] = value
        if merged:
            out = dict(merged)
            out.update(own)
        else:
            out = own
        if not self.schema.knows(tag):
            return Tagged(tag, out)
        if tag == sc.MAP:
            return out
        if tag == sc.SET:
            for key_node, value_node in node.pairs:
                if memo[id(target(value_node))] is not None:
                    self.error('значения !!set — пустые', target(value_node))
            return set(out)
        self.error(f'тег {tag} у отображения', node)

    def _merge(self, merged, value_node, value):
        """`<<: *base` или `<<: [*a, *b]` — ключи источников, которых ещё нет (раньше стоящий сильнее)."""
        source = target(value_node)
        sources = [(source, value)]
        if isinstance(source, SequenceNode):
            sources = [(target(item), part) for item, part in zip(source.items, value)]
        for item, part in sources:
            if not isinstance(item, MappingNode) or not isinstance(part, dict):
                self.error('ключ слияния «<<» ждёт отображение или список отображений', item)
            for key, entry in part.items():
                merged.setdefault(key, entry)
