# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сборщик (§3.2.2): события → граф узлов. Ссылка `*a` — тот же объект узла, что под якорем `&a`; узел помнит тег,
стиль, позиции в исходном тексте (`start`, `end`, `lead` — конец индикатора перед узлом).

Защита от «бомб» — счёт по графу, до раскрытия: вес узла — число узлов, которые он даст в значении с учётом ссылок
(`limits.MAX_NODES`, `limits.MAX_EXPANSION`). Ссылка на якорь изнутри его же узла (цикл) — ошибка: любой обход
значения ушёл бы в бесконечность."""

__all__ = ('ScalarNode', 'SequenceNode', 'MappingNode', 'AliasNode', 'DocumentNode', 'Composer', 'target')

from kernel.lib.yaml import parser as ev
from kernel.lib.yaml.errors import YamlError, YamlLimitError
from kernel.lib.yaml.limits import MAX_EXPANSION, MAX_NODES


class ScalarNode:
    __slots__ = ('tag', 'value', 'style', 'start', 'end', 'anchor', 'lead', 'weight')

    def __init__(self, tag, value, style, start, end, anchor=None, lead=None):
        self.tag = tag
        self.value = value
        self.style = style
        self.start = start
        self.end = end
        self.anchor = anchor
        self.lead = lead
        self.weight = 1

    def __repr__(self):
        return f'ScalarNode({self.tag!r}, {self.value!r}, {self.style!r})'


class SequenceNode:
    __slots__ = ('tag', 'items', 'flow', 'start', 'end', 'anchor', 'lead', 'weight')

    def __init__(self, tag, flow, start, anchor=None, lead=None):
        self.tag = tag
        self.items = []
        self.flow = flow
        self.start = start
        self.end = start
        self.anchor = anchor
        self.lead = lead
        self.weight = 1

    def __repr__(self):
        return f'SequenceNode({self.tag!r}, {self.items!r})'


class MappingNode:
    __slots__ = ('tag', 'pairs', 'flow', 'start', 'end', 'anchor', 'lead', 'weight')

    def __init__(self, tag, flow, start, anchor=None, lead=None):
        self.tag = tag
        self.pairs = []
        self.flow = flow
        self.start = start
        self.end = start
        self.anchor = anchor
        self.lead = lead
        self.weight = 1

    def __repr__(self):
        return f'MappingNode({self.tag!r}, {self.pairs!r})'


class DocumentNode:
    """Документ потока: корень, версия `%YAML`, объявленные `%TAG`, явные ли начало (`---`) и конец (`...`)."""

    __slots__ = ('root', 'version', 'tags', 'start', 'end', 'explicit_start', 'explicit_end', 'index')

    def __init__(self, root, version, tags, start, end, explicit_start, explicit_end, index):
        self.root = root
        self.version = version
        self.tags = tags
        self.start = start
        self.end = end
        self.explicit_start = explicit_start
        self.explicit_end = explicit_end
        self.index = index


_NOTHING = object()


class Composer:
    def __init__(self, parser, source):
        self.parser = parser
        self.source = source

    def error(self, message, position, kind='compose'):
        line, column = self.source.locate(position)
        raise YamlError(message, line, column, kind)

    def documents(self):
        """Генератор `DocumentNode` по одному документу потока."""
        events = self.parser.events()
        next(events)                                          # начало потока
        index = 0
        for event in events:
            if event.kind == ev.STREAM_END:
                return
            yield self._document(event, events, index)
            index += 1

    def _document(self, start, events, index):
        anchors = {}
        stack = []                     # [узел, ожидающий ключ]
        opened = set()                 # id узлов, которые ещё собираются (ссылка на них — цикл)
        sources = 0
        root = None
        for event in events:
            kind = event.kind
            if kind == ev.DOCUMENT_END:
                if root is not None and root.weight > MAX_EXPANSION * max(sources, 1):
                    line, column = self.source.locate(start.start)
                    raise YamlLimitError(f'ссылки раскрывают документ в {root.weight} узлов — больше '
                                         f'{MAX_EXPANSION} × {sources} узлов текста', line, column)
                return DocumentNode(root, start.version, start.tags, start.start, event.end, start.explicit,
                                    event.explicit, index)
            if kind == ev.ALIAS:
                node = anchors.get(event.anchor)
                if node is None:
                    self.error(f'ссылка «*{event.anchor}» на необъявленный якорь', event.start)
                if id(node) in opened:
                    self.error(f'ссылка «*{event.anchor}» изнутри узла с этим якорем (цикл)', event.start)
                node = AliasNode(node, event.start, event.end, event.lead)
            elif kind == ev.SCALAR:
                sources += 1
                node = ScalarNode(event.tag, event.value, event.style, event.start, event.end, event.anchor,
                                  event.lead)
                if event.anchor is not None:
                    anchors[event.anchor] = node
            elif kind in (ev.SEQUENCE_START, ev.MAPPING_START):
                sources += 1
                cls = SequenceNode if kind == ev.SEQUENCE_START else MappingNode
                node = cls(event.tag, event.flow, event.start, event.anchor, event.lead)
                if event.anchor is not None:
                    anchors[event.anchor] = node
                opened.add(id(node))
                stack.append([node, _NOTHING])
                continue
            else:                                              # конец коллекции
                node = stack.pop()[0]
                opened.discard(id(node))
                # Блочная коллекция кончается на конце последнего узла (конец блока сканер ставит на следующий
                # токен — за комментариями и пустыми строками); flow — на закрывающей скобке.
                last = (node.items[-1] if node.items else None) if isinstance(node, SequenceNode) else (
                    node.pairs[-1][1] if node.pairs else None)
                node.end = event.end if node.flow or last is None else last.end
                if node.weight > MAX_NODES:
                    line, column = self.source.locate(node.start)
                    raise YamlLimitError(f'ссылки раскрывают узел в {node.weight} узлов — больше {MAX_NODES}',
                                         line, column)
            if not stack:
                root = node.target if isinstance(node, AliasNode) else node
                continue
            top = stack[-1]
            parent = top[0]
            if isinstance(node, AliasNode):
                parent.weight += node.target.weight
            else:
                parent.weight += node.weight
            if isinstance(parent, SequenceNode):
                parent.items.append(node)
            elif top[1] is _NOTHING:
                top[1] = node
            else:
                parent.pairs.append((top[1], node))
                top[1] = _NOTHING
        raise AssertionError('поток событий кончился внутри документа')


class AliasNode:
    """Место ссылки в графе: сам узел-цель плюс позиция ссылки в тексте (для правки документа)."""

    __slots__ = ('target', 'start', 'end', 'lead')

    def __init__(self, target, start, end, lead):
        self.target = target
        self.start = start
        self.end = end
        self.lead = lead

    def __repr__(self):
        return f'Alias({self.target!r})'



def target(node):
    """Узел значения: у ссылки — узел под якорем, у остальных — сам узел."""
    return node.target if isinstance(node, AliasNode) else node
