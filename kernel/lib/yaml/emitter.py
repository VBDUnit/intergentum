# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Эмиттер: граф узлов (от представителя) → текст YAML. Блочный стиль; пустые коллекции — `{}` и `[]`; отображение
в элементе списка начинается на строке `- `; длинные простые и одинарные скаляры значений переносятся по пробелам
на ширине `width` (чтение сворачивает перенос обратно в пробел). Выход — функция графа: никаких зависимостей от
окружения, времени, порядка обхода словарей Python сверх порядка вставки.

`flow_text` — тот же узел одной строкой flow-стиля (для правки документа внутри `[…]` / `{…}`)."""

__all__ = ('Emitter',)

from kernel.lib.yaml.composer import MappingNode, ScalarNode, SequenceNode
from kernel.lib.yaml.errors import YamlLimitError
from kernel.lib.yaml.limits import MAX_DEPTH, MAX_PLAIN_KEY
from kernel.lib.yaml.representer import quote_double, quote_single, tag_text
from kernel.lib.yaml.scanner import LITERAL, PLAIN, SINGLE

_COMPACT = ('- ', '? ', ': ')


class Emitter:
    def __init__(self, schema, *, indent=2, width=100):
        if not isinstance(indent, int) or not 2 <= indent <= 9:
            raise ValueError('шаг отступа YAML — от 2 до 9')
        if not isinstance(width, int) or width < 20:
            raise ValueError('ширина строки YAML — не меньше 20')
        self.schema = schema
        self.step = indent
        self.width = width

    # --- документ ---

    def document(self, node, *, explicit_start=False):
        """Текст документа с завершающим переводом строки."""
        lines = []
        self.node(node, '---' if explicit_start else '', -1, lines, 0)
        if explicit_start and lines and lines[0] == '---' and len(lines) == 1:
            lines.append('')
        return '\n'.join(lines) + '\n'

    def node(self, node, head, level, lines, depth):
        """Записать узел, начиная со строки `head` (текст перед узлом на его первой строке: `ключ:`, `- `, `? `,
        `: ` или пусто у корня). `level` — отступ блока, которому узел принадлежит (−1 у корня)."""
        if depth > MAX_DEPTH:
            raise YamlLimitError(f'вложенность значения глубже {MAX_DEPTH} уровней')
        tag = tag_text(node.tag) if node.tag is not None else ''
        if isinstance(node, ScalarNode) or (not node.pairs if isinstance(node, MappingNode) else not node.items):
            self._inline(node, head, level, lines, tag)
            return
        compact = head.endswith(_COMPACT) and not tag
        if compact:
            column = len(head)
        else:
            if tag:
                lines.append(_join(head, tag))
            elif head:
                lines.append(head)
            column = 0 if level < 0 and not head.endswith(_COMPACT) else (
                len(head) if head.endswith(_COMPACT) else level + self.step)
            head = None
        pad = ' ' * column
        if isinstance(node, SequenceNode):
            for index, item in enumerate(node.items):
                first = head if compact and index == 0 else pad
                self.node(item, first + '- ', column, lines, depth + 1)
        else:
            for index, (key, value) in enumerate(node.pairs):
                first = head if compact and index == 0 else pad
                self._pair(key, value, first, column, lines, depth + 1)

    def _pair(self, key, value, head, column, lines, depth):
        text = self._key_text(key)
        if text is not None:
            self.node(value, head + text + ':', column, lines, depth)
            return
        self.node(key, head + '? ', column, lines, depth)
        self.node(value, ' ' * column + ': ', column, lines, depth)

    def _key_text(self, key):
        """Неявный ключ: скаляр одной строкой не длиннее 1024 символов; иначе — `None` (явный ключ `? `)."""
        if not isinstance(key, ScalarNode):
            return None
        tag = tag_text(key.tag) + ' ' if key.tag is not None else ''
        if key.style == PLAIN and key.value:
            text = key.value
        elif key.style == SINGLE or (key.style == PLAIN and not key.value):
            text = quote_single(key.value)
        else:
            text = quote_double(key.value)
        text = tag + text
        if len(text) > MAX_PLAIN_KEY or '\n' in text:
            return None
        return text

    def _inline(self, node, head, level, lines, tag):
        if isinstance(node, MappingNode):
            lines.append(_join(head, (tag + ' ' if tag else '') + '{}'))
            return
        if isinstance(node, SequenceNode):
            lines.append(_join(head, (tag + ' ' if tag else '') + '[]'))
            return
        prefix = tag + ' ' if tag else ''
        style = node.style
        text = node.value
        if style == LITERAL:
            content = level + self.step if level >= 0 else self.step
            header, body = self._literal(text, content - level if level >= 0 else content)
            lines.append(_join(head, prefix + header))
            pad = ' ' * content
            lines.extend(pad + line if line else '' for line in body)
            return
        if style == PLAIN:
            written = text
        elif style == SINGLE:
            written = quote_single(text)
        else:
            written = quote_double(text)
        first = _join(head, prefix + written)
        if style in (PLAIN, SINGLE) and len(first) > self.width and head:
            continuation = ' ' * (level + self.step if level >= 0 else self.step)
            lines.extend(self._fold(_join(head, prefix), written, continuation, style == PLAIN))
            return
        lines.append(first)

    def _fold(self, lead, written, pad, plain):
        """Перенос по одиночным пробелам между непробельными символами: свёртка при чтении вернёт пробел. Слово,
        начинающееся с `#`, у простого скаляра на новую строку не переносится (стало бы комментарием)."""
        words = written.split(' ')
        if any(not word for word in words):
            return [lead + written]
        out = []
        line = lead + words[0]
        for word in words[1:]:
            if len(line) + 1 + len(word) > self.width and not (plain and word.startswith('#')) and \
                    len(line) > len(pad):
                out.append(line)
                line = pad + word
            else:
                line += ' ' + word
        out.append(line)
        return out

    def _literal(self, text, indicator):
        """Заголовок (`|`, `|-`, `|+`, с индикатором отступа, когда содержимое начинают пробелы) и строки тела."""
        if not text.endswith('\n'):
            chomp, body = '-', text
        elif text.endswith('\n\n') or text == '\n':
            chomp, body = '+', text[:-1]
        else:
            chomp, body = '', text[:-1]
        rows = body.split('\n')
        first = next((row for row in rows if row), '')
        marked = first[:1] == ' ' or any(row and not row.strip(' ') for row in rows)
        return '|' + (str(indicator) if marked else '') + chomp, rows

    # --- flow одной строкой ---

    def flow_text(self, node, depth=0):
        if depth > MAX_DEPTH:
            raise YamlLimitError(f'вложенность значения глубже {MAX_DEPTH} уровней')
        tag = tag_text(node.tag) + ' ' if node.tag is not None else ''
        if isinstance(node, ScalarNode):
            # Простой стиль представитель выбрал с проверкой блочного контекста; flow добавляет запрет индикаторов.
            if node.style == PLAIN and node.value and not any(ch in ',[]{}' for ch in node.value):
                return tag + node.value
            return tag + quote_double(node.value)
        if isinstance(node, SequenceNode):
            return tag + '[' + ', '.join(self.flow_text(item, depth + 1) for item in node.items) + ']'
        return tag + '{' + ', '.join(f'{self.flow_text(key, depth + 1)}: {self.flow_text(value, depth + 1)}'
                                     for key, value in node.pairs) + '}'


def _join(head, text):
    if not head:
        return text
    if head.endswith(_COMPACT):
        return head + text
    return head + ' ' + text
