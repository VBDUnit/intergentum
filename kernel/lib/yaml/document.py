# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Круговая правка документа YAML (ТЗ «полный YAML в ядре», решение Я3): загрузил, поменял значение, записал — всё
прочее как было: комментарии, порядок, стили, отступы, пустые строки.

Правка — заплатка исходного текста: узел помнит своё место (`start`, `end`, `lead` — конец индикатора `:` / `- `
перед ним), и меняется только кусок тронутого узла; новое значение пишет тот же эмиттер, что у `dump`, с отступом
места. После заплатки документ разбирается заново, и значение сверяется с ожидаемым: правка, которая испортила бы
соседей, — ошибка (`YamlError` вида `document`), текст остаётся прежним.

Путь — кортеж ключей и индексов (`('services', 'web', 'ports', 0)`); отрицательный индекс — с конца. Ключ, пришедший
только слиянием `<<`, правится добавлением своего ключа (свой сильнее слитого). Где заплатка невозможна (пустые `{}`,
компактные формы `- - a`, последняя пара отображения), переписывается ближайшая охватывающая коллекция целиком."""

__all__ = ('Document',)

import copy

from kernel.lib.yaml.composer import AliasNode, MappingNode, ScalarNode, SequenceNode, target
from kernel.lib.yaml.constructor import Constructor
from kernel.lib.yaml.emitter import Emitter
from kernel.lib.yaml.errors import YamlError
from kernel.lib.yaml.loader import compose_documents, schema_for
from kernel.lib.yaml.representer import Representer
from kernel.lib.yaml.schema import StrictSchema, get_schema

_HEAD = 'X:'


class Document:
    """Один документ YAML для круговой правки: `value` — значение, `text` — текущий текст, `comments` — комментарии
    `(строка, позиция, текст)`; `get` / `set` / `delete` / `insert` по пути.

    Объект изменяемый и без своего замка: у документа один владелец; правят его из нескольких потоков — только под
    замком владельца (слой `sync/`). Каждая правка целиком: либо новый текст и значение, либо прежние."""

    def __init__(self, text, *, schema=None, indent=2, width=100):
        if schema == 'strict' or isinstance(schema, StrictSchema):
            raise YamlError('круговая правка — для полного YAML; строгий профиль пишется целиком (dump)', 0, 0,
                            'document')
        if schema is not None:
            get_schema(schema)
        self._schema_param = schema
        self._indent = indent
        self._width = width
        self._load(text)

    # --- чтение ---

    def _load(self, text):
        source, documents, scanner = compose_documents(text)
        found = None
        for document in documents:
            if found is not None:
                line, column = source.locate(document.start)
                raise YamlError('круговая правка — для одного документа; второй начинается здесь', line, column,
                                'document')
            found = document
        self.text = source.text
        self._source = source
        self._document = found
        self.schema = schema_for(self._schema_param, found.version if found is not None else None)
        self._constructor = Constructor(self.schema, source)
        self.value = self._constructor.construct(found.root) if found is not None else None
        self._has_aliases = None
        self.comments = tuple(source.locate(comment.start) + (comment.text,) for comment in scanner.comments)

    def get(self, path=()):
        value = self.value
        for step in _path(path):
            value = value[step]
        return value

    # --- правка ---

    def set(self, path, value):
        """Значение по пути: заменить или (новый ключ, индекс = длина списка) добавить."""
        path = _path(path)
        expected = copy.deepcopy(self.value)
        if not path:
            expected = copy.deepcopy(value)
        else:
            parent = _walk(expected, path[:-1])
            if isinstance(parent, list):
                index = _index(parent, path[-1], allow_end=True)
                if index == len(parent):
                    parent.append(copy.deepcopy(value))
                else:
                    parent[index] = copy.deepcopy(value)
            elif isinstance(parent, dict):
                parent[path[-1]] = copy.deepcopy(value)
            else:
                raise YamlError(f'по пути {path[:-1]!r} — не коллекция', 0, 0, 'document')
        self._apply(self._set_text(path, value), expected, path)

    def delete(self, path):
        path = _path(path)
        if not path:
            raise YamlError('удалить можно ключ или элемент, а не документ целиком', 0, 0, 'document')
        expected = copy.deepcopy(self.value)
        parent = _walk(expected, path[:-1])
        if isinstance(parent, list):
            del parent[_index(parent, path[-1])]
        elif isinstance(parent, dict):
            if path[-1] not in parent:
                raise KeyError(path[-1])
            del parent[path[-1]]
        else:
            raise YamlError(f'по пути {path[:-1]!r} — не коллекция', 0, 0, 'document')
        self._apply(self._delete_text(path), expected, None)

    def insert(self, path, index, value):
        """Вставить элемент в список по пути перед `index` (`index` = длина — в конец)."""
        path = _path(path)
        expected = copy.deepcopy(self.value)
        sequence = _walk(expected, path)
        if not isinstance(sequence, list):
            raise YamlError(f'по пути {path!r} — не список', 0, 0, 'document')
        index = _index(sequence, index, allow_end=True)
        sequence.insert(index, copy.deepcopy(value))
        self._apply(self._insert_text(path, index, value), expected, path + (index,))

    def _apply(self, text, expected, path):
        """Разобрать заплатанный текст и сверить значение; не сошлось — ошибка, документ прежний."""
        before = (self.text, self._source, self._document, self.schema, self._constructor, self.value,
                  self._has_aliases, self.comments)
        try:
            self._load(text)
        except YamlError as error:
            self._restore(before)
            raise YamlError(f'правка дала невалидный YAML ({error}) — документ не изменён', 0, 0, 'document') from None
        if self.value != expected and not (self._aliased() and path is not None and
                                           _same_at(self.value, expected, path)):
            self._restore(before)
            raise YamlError('правка задела соседние значения — документ не изменён', 0, 0, 'document')

    def _restore(self, before):
        (self.text, self._source, self._document, self.schema, self._constructor, self.value, self._has_aliases,
         self.comments) = before

    def _aliased(self):
        if self._has_aliases is None:
            self._has_aliases = self._document is not None and _has_alias(self._document.root)
        return self._has_aliases

    # --- узлы по пути ---

    def _locate(self, path):
        """Цепочка `(родитель, шаг, узел)`; у отображения шаг — номер пары; ключ только из `<<` — `None`."""
        if self._document is None:
            raise KeyError(path[0] if path else ())
        node = self._document.root
        chain = []
        for step in path:
            parent = target(node)
            if isinstance(parent, MappingNode):
                index = self._pair_index(parent, step)
                if index is None:
                    raise _Missing(parent, step, chain)
                chain.append((parent, index, parent.pairs[index][1]))
                node = parent.pairs[index][1]
            elif isinstance(parent, SequenceNode):
                index = _index(parent.items, step)
                chain.append((parent, index, parent.items[index]))
                node = parent.items[index]
            else:
                raise YamlError(f'шаг {step!r} пути — внутри скаляра', 0, 0, 'document')
        return node, chain

    def _pair_index(self, mapping, key):
        for index, (key_node, _) in enumerate(mapping.pairs):
            if self._constructor.construct(key_node) == key:
                return index
        return None

    def _column(self, collection):
        """Отступ непустой блочной коллекции — колонка первого ключа или первого `-` (не свойств узла: у
        `ключ: &a` якорь стоит на строке ключа)."""
        if isinstance(collection, MappingNode):
            position = self._pair_start(collection.pairs[0][0])
        else:
            first = collection.items[0]
            position = first.lead - 1 if first.lead is not None else first.start
        return self._source.locate(position)[1] - 1

    # --- тексты правок ---

    def _emitter(self):
        return Emitter(self.schema, indent=self._indent, width=self._width)

    def _represent(self, value):
        return Representer(self.schema).represent(value)

    def _patch(self, start, end, replacement):
        return self.text[:start] + replacement + self.text[end:]

    def _set_text(self, path, value):
        if not path:
            return self._replace_root(value)
        try:
            container, _ = self._locate(path[:-1])
        except _Missing as missing:
            raise KeyError(missing.key) from None
        container = target(container)
        if isinstance(container, SequenceNode) and isinstance(path[-1], int) and \
                _index(container.items, path[-1], allow_end=True) == len(container.items):
            return self._insert_text(path[:-1], len(container.items), value)
        try:
            node, chain = self._locate(path)
        except _Missing as missing:
            return self._add_pair(missing.parent, missing.key, value, path)
        return self._replace(chain[-1][0], node, value)

    def _replace_root(self, value):
        document = self._document
        node = self._represent(value)
        if document is None or (isinstance(target(document.root), ScalarNode) and document.root.start ==
                                document.root.end and document.root.lead is None):
            return self._emitter().document(node)
        root = document.root
        start = root.lead if root.lead is not None and document.explicit_start else root.start
        head = '---' if root.lead is not None and document.explicit_start else ''
        lines = []
        self._emitter().node(node, head, -1, lines, 0)
        text = '\n'.join(lines)
        if head:
            text = text[len(head):]
        return self._patch_block(start, root.end, text)

    def _replace(self, parent, node, value):
        """Заменить узел `node` (значение пары или элемент) в коллекции `parent`."""
        fresh = self._represent(value)
        old = target(node)
        if not parent.flow and not isinstance(old, ScalarNode) and old.flow and not isinstance(fresh, ScalarNode) \
                and not isinstance(node, AliasNode):
            # Коллекция была flow — новая пишется так же, одной строкой (стиль места сохраняется).
            return self._patch(node.start, node.end, self._emitter().flow_text(fresh))
        if parent.flow:
            text = self._emitter().flow_text(fresh)
            start = node.start
            if start == node.end and self.text[start - 1:start] == ':':
                text = ' ' + text
            return self._patch(start, node.end, text)
        column = self._column(parent)
        lines = []
        if isinstance(parent, SequenceNode):
            head = ' ' * column + '- '
            self._emitter().node(fresh, head, column, lines, 0)
        else:
            head = _HEAD
            self._emitter().node(fresh, head, column, lines, 0)
        text = '\n'.join(lines)[len(head):]
        if isinstance(parent, SequenceNode):
            text = ' ' + text if not text.startswith('\n') else text
        start = node.lead if node.lead is not None else node.start
        if isinstance(parent, SequenceNode) and self.text[start:start + 1] == ' ' and text.startswith(' '):
            start += 1
            text = text[1:]
        return self._patch_block(start, node.end, text)

    def _patch_block(self, start, end, text):
        """Заплатка блочного значения: хвостовой комментарий строки старого значения переезжает на первую строку
        нового, если новое многострочное (иначе он стал бы содержимым блок-литерала или чужой строкой)."""
        tail_end = self._source.line_end(end)
        tail = self.text[end:tail_end]
        if '\n' in text and tail.strip(' \t'):
            first, rest = text.split('\n', 1)
            return self.text[:start] + first + tail + '\n' + rest + self.text[tail_end:]
        return self._patch(start, end, text)

    def _rewrite(self, path, value):
        """Переписать коллекцию по пути целиком (там, где заплатка внутри невозможна)."""
        return self._set_text(path, value)

    def _add_pair(self, mapping, key, value, path):
        """Новый ключ в отображение: после последней пары, на её отступе."""
        if mapping.flow and mapping.pairs:
            last = mapping.pairs[-1][1]
            pair = self._emitter().flow_text(self._represent({key: value}))[1:-1]
            return self._patch(last.end, last.end, ', ' + pair)
        if not mapping.pairs:
            current = self.get(path[:-1])
            return self._rewrite(path[:-1], {**current, key: value})
        column = self._column(mapping)
        pair_node = self._represent({key: value}).pairs[0]
        lines = []
        self._emitter()._pair(pair_node[0], pair_node[1], ' ' * column, column, lines, 0)
        return self._insert_lines(mapping.pairs[-1][1], lines)

    def _insert_lines(self, after, lines):
        """Строки сразу за строкой, на которой кончается узел `after` (с её хвостовым комментарием)."""
        end = self._source.line_end(after.end)
        text = '\n'.join(lines)
        return self.text[:end] + '\n' + text + self.text[end:]

    def _delete_text(self, path):
        node, chain = self._locate(path)
        parent, index, _ = chain[-1]
        if isinstance(parent, MappingNode):
            entries = len(parent.pairs)
            key_node = parent.pairs[index][0]
            first = self._pair_start(key_node)
        else:
            entries = len(parent.items)
            first = node.lead - 1 if node.lead is not None and not parent.flow else node.start
        if entries == 1:
            return self._rewrite(path[:-1], {} if isinstance(parent, MappingNode) else [])
        if parent.flow:
            return self._delete_flow_entry(parent, index, first, node)
        line_start = self._source.line_start(first)
        if self.text[line_start:first].strip(' '):
            # Компактная форма (`- a: 1` первой парой, `- - a`): коллекция переписывается целиком.
            remaining = self.get(path[:-1])
            if isinstance(remaining, dict):
                remaining = {k: v for k, v in remaining.items() if k != path[-1]}
            else:
                remaining = [v for i, v in enumerate(remaining) if i != index]
            return self._rewrite(path[:-1], remaining)
        end = self._source.next_line(node.end)
        return self.text[:line_start] + self.text[end:]

    def _pair_start(self, key_node):
        start = key_node.start
        lead = key_node.lead
        if lead is not None and lead > 0 and lead <= start and self.text[lead - 1] == '?':
            return lead - 1
        return start

    def _delete_flow_entry(self, parent, index, first, node):
        entries = parent.pairs if isinstance(parent, MappingNode) else parent.items
        end = node.end
        if index + 1 < len(entries):
            following = entries[index + 1]
            following = following[0] if isinstance(parent, MappingNode) else following
            return self.text[:first] + self.text[following.start:]
        previous = entries[index - 1]
        previous = previous[1] if isinstance(parent, MappingNode) else previous
        return self.text[:previous.end] + self.text[end:]

    def _insert_text(self, path, index, value):
        node, _ = self._locate(path) if path else (self._document.root if self._document else None, None)
        sequence = target(node) if node is not None else None
        if not isinstance(sequence, SequenceNode):
            raise YamlError(f'по пути {path!r} — не список', 0, 0, 'document')
        if isinstance(node, AliasNode) or not sequence.items:
            current = list(self.get(path))
            current.insert(index, value)
            return self._rewrite(path, current)
        fresh = self._represent(value)
        if sequence.flow:
            text = self._emitter().flow_text(fresh)
            if index < len(sequence.items):
                position = sequence.items[index].start
                return self._patch(position, position, text + ', ')
            return self._patch(sequence.items[-1].end, sequence.items[-1].end, ', ' + text)
        column = self._column(sequence)
        lines = []
        self._emitter().node(fresh, ' ' * column + '- ', column, lines, 0)
        if index < len(sequence.items):
            item = sequence.items[index]
            dash = item.lead - 1 if item.lead is not None else item.start
            line_start = self._source.line_start(dash)
            if self.text[line_start:dash].strip(' '):
                current = list(self.get(path))
                current.insert(index, value)
                return self._rewrite(path, current)
            return self._patch(line_start, line_start, '\n'.join(lines) + '\n')
        return self._insert_lines(sequence.items[-1], lines)


class _Missing(Exception):
    """Ключа нет среди своих пар отображения (нет вовсе или пришёл слиянием)."""

    def __init__(self, parent, key, chain):
        super().__init__(key)
        self.parent = parent
        self.key = key
        self.chain = chain


def _path(path):
    if isinstance(path, (str, int)):
        return (path,)
    return tuple(path)


def _index(sequence, step, allow_end=False):
    if isinstance(step, bool) or not isinstance(step, int):
        raise TypeError(f'индекс списка — целое, а не {step!r}')
    length = len(sequence)
    index = step + length if step < 0 else step
    if not 0 <= index < length + (1 if allow_end else 0):
        raise IndexError(f'индекс {step} вне списка длиной {length}')
    return index


def _walk(value, path):
    for step in path:
        value = value[step]
    return value


def _same_at(left, right, path):
    try:
        return _walk(left, path) == _walk(right, path)
    except (KeyError, IndexError, TypeError):
        return False


def _has_alias(root):
    stack = [root]
    seen = set()
    while stack:
        node = stack.pop()
        if isinstance(node, AliasNode):
            return True
        if id(node) in seen:
            continue
        seen.add(id(node))
        if isinstance(node, SequenceNode):
            stack.extend(node.items)
        elif isinstance(node, MappingNode):
            for key, value in node.pairs:
                stack.append(key)
                stack.append(value)
    return False
