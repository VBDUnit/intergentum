# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Текстовые представления размещённых блоков DOCX."""
import re
from itertools import groupby
from urllib.parse import quote

from modules.documents.lib import microviz

_MARKDOWN = re.compile(r'([\\`*_\[\]|])')


def _escape(text):
    text = text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
    return _MARKDOWN.sub(r'\\\1', text)


def _styled(spans):
    parts = []
    for (bold, italic), group in groupby(spans, key=lambda span: (span.bold, span.italic)):
        text = _escape(''.join(span.text for span in group))
        trimmed = text.strip()
        if trimmed and (bold or italic):
            marks = '*' * (2 * bold + italic)
            left = len(text) - len(text.lstrip())
            right = len(text.rstrip())
            text = text[:left] + marks + trimmed + marks + text[right:]
        parts.append(text)
    return ''.join(parts)


def _paragraph(block, markdown, heading_offset):
    visible = (span for span in block.spans if not span.hidden)
    if not markdown:
        return ''.join(span.text for span in visible).strip()
    parts = []
    for target, group in groupby(visible, key=lambda span: span.link):
        label = _styled(group)
        if target and label.strip():
            # URL внутри круглых скобок Markdown. Скобки в адресе кодируем,
            # чтобы адрес не закрыл ссылку раньше времени.
            target = quote(target, safe=':/?#[]@!$&\'+,;=%~')
            core = label.strip()
            left = len(label) - len(label.lstrip())
            right = len(label.rstrip())
            label = f'{label[:left]}[{core}]({target}){label[right:]}'
        parts.append(label)
    text = ''.join(parts).strip()
    if text and block.heading:
        return '#' * min(6, block.heading + heading_offset) + ' ' + text
    if text and block.marker:
        marker = block.marker if re.fullmatch(r'\d+[.)]', block.marker) else '-'
        return f'{marker} {text}'
    return text


def _table_rows(table, markdown):
    def cell_text(blocks):
        pieces = [text for block in blocks if (text := _block(block, markdown, in_cell=True))]
        return ('<br>' if markdown else '\n').join(pieces)

    return [[cell_text(cell) for cell in row] for row in table.rows]


def _markdown_table(rows):
    if not rows or not rows[0]:
        return ''
    lines = ['| ' + ' | '.join(rows[0]) + ' |', '|' + ' --- |' * len(rows[0])]
    lines.extend('| ' + ' | '.join(row) + ' |' for row in rows[1:])
    return '\n'.join(lines)


def _block(block, markdown, *, in_cell=False, heading_offset=0):
    if isinstance(block, microviz.DocxSourceParagraph):
        text = _paragraph(block, markdown, heading_offset)
        return text.replace('\n', '<br>') if in_cell and markdown else text
    rows = _table_rows(block, markdown)
    if markdown and not in_cell:
        return _markdown_table(rows)
    return ('<br>' if markdown else '\n').join(' · '.join(row) for row in rows)


def page_text(blocks, *, markdown, heading_offset=0):
    return '\n\n'.join(text for block in blocks
                       if (text := _block(block, markdown, heading_offset=heading_offset)))


def page_tables(blocks, *, markdown):
    for block in blocks:
        if isinstance(block, microviz.DocxSourceTable):
            rows = _table_rows(block, markdown)
            if rows and rows[0]:
                yield rows


def page_findings(blocks):
    for block in blocks:
        if isinstance(block, microviz.DocxSourceTable):
            for row in block.rows:
                for cell in row:
                    yield from page_findings(cell)
        else:
            for kind, group in groupby(block.spans, key=lambda span: span.hidden):
                if kind:
                    text = ''.join(span.text for span in group).strip()
                    if text:
                        yield kind, text
