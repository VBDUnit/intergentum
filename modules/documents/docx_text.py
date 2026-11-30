# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Текстовые представления размещённых блоков DOCX."""
import re
from html import escape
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


def _html_runs(spans):
    pieces = []
    for style, group in groupby(spans, key=lambda span: span.style):
        runs = []
        for span in group:
            value = escape(span.text, quote=False).replace('\n', '<br>')
            runs.append(f'<code class="math">{value}</code>' if span.math else value)
        value = ''.join(runs)
        css = []
        if style.size_half_points:
            css.append(f'font-size:{style.size_half_points / 2:g}pt')
        if isinstance(style.color, tuple):
            css.append('color:#%02x%02x%02x' % style.color)
        if isinstance(style.background, tuple):
            css.append('background-color:#%02x%02x%02x' % style.background)
        if style.bold:
            value = f'<strong>{value}</strong>'
        if style.italic:
            value = f'<em>{value}</em>'
        decorations = [name for name, enabled in (('underline', style.underline), ('line-through', style.strike))
                       if enabled]
        if decorations:
            css.append('text-decoration:' + ' '.join(decorations))
        if css:
            value = f'<span style="{";".join(css)}">{value}</span>'
        pieces.append(value)
    return ''.join(pieces)


def _html_inline(block):
    pieces = []
    for target, group in groupby((span for span in block.spans if not span.hidden), key=lambda span: span.link):
        value = _html_runs(group)
        # Only document anchors and ordinary navigable addresses become active links.
        if target:
            attr = 'href' if re.match(r'^(?:https?://|mailto:|#)', target, re.I) else 'data-href'
            value = f'<a {attr}="{escape(target, quote=True)}">{value}</a>'
        pieces.append(value)
    return ''.join(pieces)


def _html_table(table):
    spans = {(r, c): (h, w) for r, c, h, w in table.merges}
    covered = {(r, c) for top, left, h, w in table.merges
               for r in range(top, top + h) for c in range(left, left + w) if (r, c) != (top, left)}
    rows = []
    for r, row in enumerate(table.rows):
        tag = 'th' if r in table.headers else 'td'
        cells = []
        for c, blocks in enumerate(row):
            if (r, c) in covered:
                continue
            h, w = spans.get((r, c), (1, 1))
            extent = (f' rowspan="{h}"' if h > 1 else '') + (f' colspan="{w}"' if w > 1 else '')
            cells.append(f'<{tag}{extent}>{page_html(blocks)}</{tag}>')
        rows.append('<tr>' + ''.join(cells) + '</tr>')
    return '<table>' + ''.join(rows) + '</table>'


def _list_tag(block):
    if isinstance(block, microviz.DocxSourceParagraph) and block.marker:
        return 'ol' if re.fullmatch(r'\d+[.)]', block.marker) else 'ul'
    return ''


def page_html(blocks, heading_offset=0):
    parts = []
    for list_tag, group in groupby(blocks, key=_list_tag):
        if list_tag:
            items = []
            for block in group:
                number = f' value="{block.marker[:-1]}"' if list_tag == 'ol' else ''
                items.append(f'<li{number}>{_html_inline(block)}</li>')
            parts.append(f'<{list_tag}>' + ''.join(items) + f'</{list_tag}>')
            continue
        for block in group:
            if isinstance(block, microviz.DocxSourceTable):
                parts.append(_html_table(block))
            else:
                value = _html_inline(block)
                if value:
                    tag = f'h{min(6, block.heading + heading_offset)}' if block.heading else 'p'
                    parts.append(f'<{tag}>{value}</{tag}>')
    return '\n'.join(parts)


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
