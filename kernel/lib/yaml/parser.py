# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Парсер YAML 1.2.2 (§3.2, гл. 9): токены → события. Автомат со стеком состояний, без рекурсии: вложенность
в 512 уровней не упирается в стек Python. Теги разрешаются по директивам `%TAG` документа.

События несут позиции в исходном тексте; узел значения помнит ещё `lead` — конец индикатора перед ним (`:` пары,
`- ` элемента, `---` документа): с этого места круговая правка документа пишет новое значение."""

__all__ = ('Event', 'Parser', 'DEFAULT_TAGS', 'CORE_PREFIX')

from kernel.lib.yaml import scanner as tk
from kernel.lib.yaml.errors import YamlError
from kernel.lib.yaml.limits import MAX_DEPTH, check_depth

STREAM_START = 'stream-start'
STREAM_END = 'stream-end'
DOCUMENT_START = 'document-start'
DOCUMENT_END = 'document-end'
ALIAS = 'alias'
SCALAR = 'scalar'
SEQUENCE_START = 'sequence-start'
SEQUENCE_END = 'sequence-end'
MAPPING_START = 'mapping-start'
MAPPING_END = 'mapping-end'

CORE_PREFIX = 'tag:yaml.org,2002:'
DEFAULT_TAGS = {'!': '!', '!!': CORE_PREFIX}

_NAMES = {
    tk.STREAM_START: 'начало потока', tk.STREAM_END: 'конец текста', tk.DIRECTIVE: 'директива',
    tk.DOCUMENT_START: '«---»', tk.DOCUMENT_END: '«...»', tk.BLOCK_SEQUENCE_START: 'блочный список',
    tk.BLOCK_MAPPING_START: 'блочное отображение', tk.BLOCK_END: 'конец блока', tk.FLOW_SEQUENCE_START: '«[»',
    tk.FLOW_SEQUENCE_END: '«]»', tk.FLOW_MAPPING_START: '«{»', tk.FLOW_MAPPING_END: '«}»', tk.BLOCK_ENTRY: '«- »',
    tk.FLOW_ENTRY: '«,»', tk.KEY: 'ключ', tk.VALUE: '«:»', tk.ALIAS: 'ссылка «*»', tk.ANCHOR: 'якорь «&»',
    tk.TAG: 'тег', tk.SCALAR: 'скаляр',
}


class Event:
    __slots__ = ('kind', 'start', 'end', 'anchor', 'tag', 'value', 'style', 'flow', 'explicit', 'version',
                 'tags', 'lead')

    def __init__(self, kind, start, end, *, anchor=None, tag=None, value=None, style=None, flow=False,
                 explicit=False, version=None, tags=None, lead=None):
        self.kind = kind
        self.start = start
        self.end = end
        self.anchor = anchor
        self.tag = tag
        self.value = value
        self.style = style
        self.flow = flow
        self.explicit = explicit
        self.version = version
        self.tags = tags
        self.lead = lead

    def __repr__(self):
        return f'Event({self.kind}, {self.value!r}, tag={self.tag!r}, anchor={self.anchor!r})'


class Parser:
    """`events()` — генератор событий потока. `allow_properties=False` — якоря, ссылки и теги вне профиля
    (строгий профиль, `strict.py`)."""

    def __init__(self, scanner, *, allow_properties=True):
        self.scanner = scanner
        self.allow_properties = allow_properties
        self.states = []
        self.state = self._stream_start
        self.tags = dict(DEFAULT_TAGS)
        self.depth = 0
        self.ended_explicitly = True
        self.lead = None

    def error(self, message, position):
        line, column = self.scanner.source.locate(position)
        raise YamlError(message, line, column, 'parse')

    def unexpected(self, what):
        token = self.scanner.peek()
        self.error(f'ожидалось: {what}; встретилось: {_NAMES[token.kind]}', token.start)

    def events(self):
        while self.state is not None:
            event = self.state()
            if event is not None:
                yield event

    def _check(self, *kinds):
        return self.scanner.check(*kinds)

    def _take(self):
        return self.scanner.take()

    def _pop(self):
        self.state = self.states.pop() if self.states else None

    # --- поток и документы ---

    def _stream_start(self):
        token = self._take()
        self.state = self._implicit_document_start
        return Event(STREAM_START, token.start, token.end)

    def _implicit_document_start(self):
        if not self._check(tk.DIRECTIVE, tk.DOCUMENT_START, tk.STREAM_END):
            self.tags = dict(DEFAULT_TAGS)
            token = self.scanner.peek()
            self.states.append(self._document_end)
            self.state = self._block_node
            self.lead = token.start
            return Event(DOCUMENT_START, token.start, token.start, explicit=False)
        return self._document_start()

    def _document_start(self):
        while self._check(tk.DOCUMENT_END):
            self._take()
            self.ended_explicitly = True
        if self._check(tk.STREAM_END):
            token = self._take()
            self.state = None
            return Event(STREAM_END, token.start, token.end)
        if self.ended_explicitly and not self._check(tk.DIRECTIVE, tk.DOCUMENT_START):
            # За «...» — голый документ без «---» (§9.2, пример 9.3).
            self.ended_explicitly = False
            return self._implicit_document_start()
        start = self.scanner.peek().start
        if self._check(tk.DIRECTIVE) and not self.ended_explicitly:
            self.error('директивы после документа — только за «...»', start)
        version, tags = self._directives()
        if not self._check(tk.DOCUMENT_START):
            self.unexpected('«---» (начало документа)')
        token = self._take()
        self.states.append(self._document_end)
        self.state = self._document_content
        self.lead = token.end
        return Event(DOCUMENT_START, start, token.end, explicit=True, version=version, tags=tags)

    def _directives(self):
        version = None
        self.tags = dict(DEFAULT_TAGS)
        declared = {}
        while self._check(tk.DIRECTIVE):
            token = self._take()
            name, value = token.value
            if name == 'YAML':
                if version is not None:
                    self.error('директива %YAML повторяется', token.start)
                if value[0] != 1:
                    self.error(f'версия YAML {value[0]}.{value[1]} не поддерживается: только 1.x', token.start)
                version = value
            elif name == 'TAG':
                handle, prefix = value
                if handle in declared:
                    self.error(f'префикс тега «{handle}» объявлен дважды', token.start)
                declared[handle] = prefix
                self.tags[handle] = prefix
        return version, dict(declared)

    def _document_content(self):
        if self._check(tk.DIRECTIVE, tk.DOCUMENT_START, tk.DOCUMENT_END, tk.STREAM_END):
            token = self.scanner.peek()
            self._pop()
            return self._empty(token.start)
        return self._block_node()

    def _document_end(self):
        token = self.scanner.peek()
        start = end = token.start
        explicit = False
        if self._check(tk.DOCUMENT_END):
            end = self._take().end
            explicit = True
        elif not self._check(tk.DOCUMENT_START, tk.STREAM_END):
            self.unexpected('конец документа')
        self.ended_explicitly = explicit
        self.state = self._document_start
        return Event(DOCUMENT_END, start, end, explicit=explicit)

    # --- узлы ---

    def _block_node(self):
        return self._node(block=True)

    def _block_node_or_indentless(self):
        return self._node(block=True, indentless=True)

    def _flow_node(self):
        return self._node(block=False)

    def _node(self, block, indentless=False):
        lead, self.lead = self.lead, None
        if self._check(tk.ALIAS):
            token = self._take()
            if not self.allow_properties:
                self.error('ссылки «*» вне профиля', token.start)
            self._pop()
            return Event(ALIAS, token.start, token.end, anchor=token.value, lead=lead)
        anchor = tag = None
        start = properties_end = None
        while self._check(tk.ANCHOR, tk.TAG):
            token = self._take()
            properties_end = token.end
            if not self.allow_properties:
                self.error(('якоря «&»' if token.kind == tk.ANCHOR else 'теги «!»') + ' вне профиля', token.start)
            if start is None:
                start = token.start
            if token.kind == tk.ANCHOR:
                if anchor is not None:
                    self.error('у узла два якоря', token.start)
                anchor = token.value
            else:
                if tag is not None:
                    self.error('у узла два тега', token.start)
                tag = self._resolve_tag(token)
        token = self.scanner.peek()
        if start is None:
            start = token.start
        if indentless and token.kind == tk.BLOCK_ENTRY:
            self._open(token.start)
            self.state = self._indentless_entry
            return Event(SEQUENCE_START, start, token.start, anchor=anchor, tag=tag, lead=lead)
        if token.kind == tk.SCALAR:
            self._take()
            self._pop()
            return Event(SCALAR, start, token.end, anchor=anchor, tag=tag, value=token.value, style=token.style,
                         lead=lead)
        if token.kind == tk.FLOW_SEQUENCE_START:
            self._open(token.start)
            self.state = self._flow_sequence_first
            return Event(SEQUENCE_START, start, token.start, anchor=anchor, tag=tag, flow=True, lead=lead)
        if token.kind == tk.FLOW_MAPPING_START:
            self._open(token.start)
            self.state = self._flow_mapping_first
            return Event(MAPPING_START, start, token.start, anchor=anchor, tag=tag, flow=True, lead=lead)
        if block and token.kind == tk.BLOCK_SEQUENCE_START:
            self._open(token.start)
            self.state = self._block_sequence_first
            return Event(SEQUENCE_START, start, token.start, anchor=anchor, tag=tag, lead=lead)
        if block and token.kind == tk.BLOCK_MAPPING_START:
            self._open(token.start)
            self.state = self._block_mapping_first
            return Event(MAPPING_START, start, token.start, anchor=anchor, tag=tag, lead=lead)
        if anchor is not None or tag is not None:
            self._pop()
            return Event(SCALAR, start, properties_end, anchor=anchor, tag=tag, value='', style=tk.PLAIN, lead=lead)
        self.unexpected('узел (значение)')

    def _open(self, position):
        self.depth += 1
        if self.depth > MAX_DEPTH:
            line, column = self.scanner.source.locate(position)
            check_depth(self.depth, line, column)

    def _close(self):
        self.depth -= 1

    def _resolve_tag(self, token):
        handle, suffix = token.value
        if handle is None:
            return suffix
        if handle == '!' and suffix == '':
            return '!'
        if handle not in self.tags:
            self.error(f'префикс тега «{handle}» не объявлен директивой %TAG', token.start)
        return self.tags[handle] + suffix

    def _empty(self, position):
        lead, self.lead = self.lead, None
        return Event(SCALAR, position, position, value='', style=tk.PLAIN, lead=lead if lead is not None else position)

    # --- блочные коллекции ---

    def _block_sequence_first(self):
        self._take()
        return self._block_sequence_entry()

    def _block_sequence_entry(self):
        if self._check(tk.BLOCK_ENTRY):
            token = self._take()
            self.lead = token.end
            if not self._check(tk.BLOCK_ENTRY, tk.BLOCK_END):
                self.states.append(self._block_sequence_entry)
                return self._block_node()
            self.state = self._block_sequence_entry
            return self._empty(token.end)
        if not self._check(tk.BLOCK_END):
            self.unexpected('«- » или конец списка')
        token = self._take()
        self._close()
        self._pop()
        return Event(SEQUENCE_END, token.start, token.end)

    def _indentless_entry(self):
        if self._check(tk.BLOCK_ENTRY):
            token = self._take()
            self.lead = token.end
            if not self._check(tk.BLOCK_ENTRY, tk.KEY, tk.VALUE, tk.BLOCK_END):
                self.states.append(self._indentless_entry)
                return self._block_node()
            self.state = self._indentless_entry
            return self._empty(token.end)
        token = self.scanner.peek()
        self._close()
        self._pop()
        return Event(SEQUENCE_END, token.start, token.start)

    def _block_mapping_first(self):
        self._take()
        return self._block_mapping_key()

    def _block_mapping_key(self):
        if self._check(tk.KEY):
            token = self._take()
            self.lead = token.end
            if not self._check(tk.KEY, tk.VALUE, tk.BLOCK_END):
                self.states.append(self._block_mapping_value)
                return self._block_node_or_indentless()
            self.state = self._block_mapping_value
            return self._empty(token.end)
        if self._check(tk.VALUE):
            token = self.scanner.peek()
            self.state = self._block_mapping_value
            return self._empty(token.start)
        if not self._check(tk.BLOCK_END):
            self.unexpected('ключ отображения')
        token = self._take()
        self._close()
        self._pop()
        return Event(MAPPING_END, token.start, token.end)

    def _block_mapping_value(self):
        if self._check(tk.VALUE):
            token = self._take()
            self.lead = token.end
            if not self._check(tk.KEY, tk.VALUE, tk.BLOCK_END):
                self.states.append(self._block_mapping_key)
                return self._block_node_or_indentless()
            self.state = self._block_mapping_key
            return self._empty(token.end)
        self.state = self._block_mapping_key
        return self._empty(self.scanner.peek().start)

    # --- flow-коллекции ---

    def _flow_sequence_first(self):
        self._take()
        return self._flow_sequence_entry(first=True)

    def _flow_sequence_next(self):
        return self._flow_sequence_entry(first=False)

    def _flow_sequence_entry(self, first):
        if not self._check(tk.FLOW_SEQUENCE_END):
            if not first:
                if not self._check(tk.FLOW_ENTRY):
                    self.unexpected('«,» или «]»')
                self._take()
            if self._check(tk.KEY):
                token = self._take()
                self.state = self._flow_pair_key
                self._open(token.start)
                self.lead = token.end
                return Event(MAPPING_START, token.start, token.start, flow=True)
            if self._check(tk.VALUE):
                token = self.scanner.peek()
                self._open(token.start)
                self.state = self._flow_pair_empty_key
                return Event(MAPPING_START, token.start, token.start, flow=True)
            if not self._check(tk.FLOW_SEQUENCE_END):
                self.lead = None
                self.states.append(self._flow_sequence_next)
                return self._flow_node()
        token = self._take()
        self._close()
        self._pop()
        return Event(SEQUENCE_END, token.start, token.end)

    def _flow_pair_empty_key(self):
        self.state = self._flow_pair_value
        return self._empty(self.scanner.peek().start)

    def _flow_pair_key(self):
        if not self._check(tk.VALUE, tk.FLOW_ENTRY, tk.FLOW_SEQUENCE_END):
            self.states.append(self._flow_pair_value)
            return self._flow_node()
        self.state = self._flow_pair_value
        return self._empty(self.scanner.peek().start)

    def _flow_pair_value(self):
        if self._check(tk.VALUE):
            token = self._take()
            self.lead = token.end
            if not self._check(tk.FLOW_ENTRY, tk.FLOW_SEQUENCE_END):
                self.states.append(self._flow_pair_end)
                return self._flow_node()
            self.state = self._flow_pair_end
            return self._empty(token.end)
        self.state = self._flow_pair_end
        return self._empty(self.scanner.peek().start)

    def _flow_pair_end(self):
        self.state = self._flow_sequence_next
        token = self.scanner.peek()
        self._close()
        return Event(MAPPING_END, token.start, token.start)

    def _flow_mapping_first(self):
        self._take()
        return self._flow_mapping_key(first=True)

    def _flow_mapping_next(self):
        return self._flow_mapping_key(first=False)

    def _flow_mapping_key(self, first):
        if not self._check(tk.FLOW_MAPPING_END):
            if not first:
                if not self._check(tk.FLOW_ENTRY):
                    self.unexpected('«,» или «}»')
                self._take()
            if self._check(tk.KEY):
                token = self._take()
                self.lead = token.end
                if not self._check(tk.VALUE, tk.FLOW_ENTRY, tk.FLOW_MAPPING_END):
                    self.states.append(self._flow_mapping_value)
                    return self._flow_node()
                self.state = self._flow_mapping_value
                return self._empty(token.end)
            if self._check(tk.VALUE):
                self.state = self._flow_mapping_value
                return self._empty(self.scanner.peek().start)
            if not self._check(tk.FLOW_MAPPING_END):
                # Ключ без индикатора `? `, который сканер не признал неявным (многострочный — §7.4.2 пускает
                # такие во flow-отображении, пример 9.4): `:` за ним — его значение, нет `:` — пустое значение.
                self.lead = None
                self.states.append(self._flow_mapping_value)
                return self._flow_node()
        token = self._take()
        self._close()
        self._pop()
        return Event(MAPPING_END, token.start, token.end)

    def _flow_mapping_value(self):
        if self._check(tk.VALUE):
            token = self._take()
            self.lead = token.end
            if not self._check(tk.FLOW_ENTRY, tk.FLOW_MAPPING_END):
                self.states.append(self._flow_mapping_next)
                return self._flow_node()
            self.state = self._flow_mapping_next
            return self._empty(token.end)
        self.state = self._flow_mapping_next
        return self._empty(self.scanner.peek().start)

