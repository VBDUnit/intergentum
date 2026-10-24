# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Разделы markdown для тулов (арх §7: `get_markdown_toc`, `read_markdown_section`, `edit_markdown_section`,
`append_markdown_section`): заголовки ATX (`#`…`######`) и setext (подчёркивание `===` / `---`), без строк внутри
огороженного кода (```` ``` ```` и `~~~`). Раздел — от строки заголовка до следующего заголовка того же или более
высокого уровня (со всеми подразделами).

Чистые функции над списком строк; заголовок раздела ищет `fuzzy.pick_heading`, путь раздела через ` > ` —
по уровням: каждый следующий ищется среди подразделов найденного."""
import dataclasses

from modules.files import fuzzy

PATH_SEPARATOR = ' > '
_FENCES = ('```', '~~~')


@dataclasses.dataclass(frozen=True)
class Heading:
    """Заголовок: уровень 1–6, текст как в файле, номер строки заголовка (с нуля), строк заголовка (2 у setext)."""
    level: int
    text: str
    line: int
    height: int = 1


def _atx(line):
    stripped = line.lstrip(' ')
    if len(line) - len(stripped) > 3 or not stripped.startswith('#'):
        return None
    level = len(stripped) - len(stripped.lstrip('#'))
    rest = stripped[level:]
    if level > 6 or (rest and not rest[0].isspace()):
        return None
    text = rest.strip()
    trimmed = text.rstrip('#')
    if trimmed != text and (not trimmed or trimmed[-1].isspace()):
        text = trimmed.strip()
    return level, text


def _setext(line):
    stripped = line.strip()
    if stripped and set(stripped) == {'='}:
        return 1
    if len(stripped) >= 2 and set(stripped) == {'-'}:
        return 2
    return None


def headings(lines):
    """Заголовки файла по порядку (кортеж `Heading`)."""
    out = []
    fence = None
    previous_text = None
    for index, raw in enumerate(lines):
        line = raw.rstrip('\r\n')
        marker = line.lstrip()[:3]
        if fence is not None:
            if marker == fence:
                fence = None
            previous_text = None
            continue
        if marker in _FENCES:
            fence = marker
            previous_text = None
            continue
        atx = _atx(line)
        if atx is not None:
            out.append(Heading(atx[0], atx[1], index))
            previous_text = None
            continue
        level = _setext(line)
        if level is not None and previous_text is not None:
            out.append(Heading(level, previous_text[1].strip(), previous_text[0], 2))
            previous_text = None
            continue
        previous_text = (index, line) if line.strip() and not line.startswith((' ' * 4, '\t')) else None
    return tuple(out)


def section_end(all_headings, heading, total):
    """Строка (с нуля, не включая) конца раздела: следующий заголовок того же или более высокого уровня."""
    for other in all_headings:
        if other.line > heading.line and other.level <= heading.level:
            return other.line
    return total


def children(all_headings, heading, total):
    end = section_end(all_headings, heading, total)
    return tuple(other for other in all_headings if heading.line < other.line < end)


def find_section(all_headings, wanted, total, threshold, margin, suggest):
    """Раздел по заголовку или пути через ` > ` → `fuzzy.Pick` последнего уровня (ступени — по уровням)."""
    candidates = all_headings
    picked = None
    worst = 1.0
    for part in [piece for piece in wanted.split(PATH_SEPARATOR) if piece.strip()]:
        picked = fuzzy.pick_heading(part, candidates, threshold, margin, suggest, key=lambda item: item.text)
        if picked.kind in ('none', 'ambiguous'):
            return picked
        worst = min(worst, picked.similarity)
        candidates = children(all_headings, picked.choice, total)
    if picked is None:
        return fuzzy.Pick('none')
    kind = 'exact' if worst == 1.0 and picked.kind == 'exact' else 'fuzzy'
    return fuzzy.Pick(kind, picked.choice, worst, picked.similar)
