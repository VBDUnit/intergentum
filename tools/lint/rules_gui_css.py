# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Запрет живых теней и фильтров в таблицах стилей интерфейса и поставляемых вкладок."""
from bisect import bisect_right
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
import re

from tools.lint.core import AREA_MODULES, Rule, Violation

_EFFECTS = frozenset(('box-shadow', 'text-shadow', 'filter', 'backdrop-filter'))
_OFF_VALUES = (['none'], ['initial'], ['unset'])
# CSS разбирается лексемами. Комментарии, строки и значения внутри функций не могут начать декларацию.
_TOKEN = re.compile(r"""/\*.*?(?:\*/|\Z)|\s+|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[\w-]+|.""", re.DOTALL)
_ATTR = re.compile(r'''([^\s=/>]+)(?:\s*=\s*("[^"]*"|'[^']*'|[^\s>]+))?''')


def _declaration(items):
    if len(items) < 3 or items[1].group() != ':':
        return None
    name = items[0].group().lower()
    plain = name.removeprefix('-webkit-').removeprefix('-moz-').removeprefix('-ms-').removeprefix('-o-')
    if plain not in _EFFECTS:
        return None
    values = [item.group().lower() for item in items[2:]]
    if values[-2:] == ['!', 'important']:
        values = values[:-2]
    if values and values not in _OFF_VALUES:
        return items[0].start(), name
    return None


def _effects(css, *, inline=False):
    items, depth, braces = [], 0, 0
    for token in _TOKEN.finditer(css):
        value = token.group()
        if value[0].isspace() or value.startswith('/*'):
            continue
        if not depth and value in ('{', '}', ';'):
            if value != '{' and (braces or inline):
                match = _declaration(items)
                if match:
                    yield match
            items.clear()
            if value == '{':
                braces += 1
            elif value == '}':
                braces -= 1
            continue
        items.append(token)
        if value in ('(', '['):
            depth += 1
        elif value in (')', ']') and depth:
            depth -= 1
    if not depth and (braces or inline):
        match = _declaration(items)
        if match:
            yield match


class _Styles(HTMLParser):
    def __init__(self, text, lines):
        super().__init__(convert_charrefs=False)
        self.effects = []
        self.lines = lines
        self.style = False
        self.feed(text)
        self.close()

    def _offset(self):
        line, column = self.getpos()
        return self.lines[line - 1] + column

    def handle_starttag(self, tag, attrs):
        self.style = tag == 'style'
        if not any(name == 'style' for name, _ in attrs):
            return
        # Берём координату атрибута из исходного тега, сохраняя строки, кавычки и соседние атрибуты.
        tokens = iter(_ATTR.finditer(self.get_starttag_text(), 1))
        next(tokens, None)  # имя тега
        for match in tokens:
            raw = match[2]
            if match[1].lower() != 'style' or raw is None:
                continue
            quoted = raw[0] in ('"', "'")
            start = self._offset() + match.start(2) + quoted
            css = raw[1:-1] if quoted else raw
            for index, name in _effects(unescape(css), inline=True):
                self.effects.append((start + index, name))

    def handle_endtag(self, tag):
        if tag == 'style':
            self.style = False

    def handle_data(self, data):
        if self.style:
            self.effects.extend((self._offset() + index, name) for index, name in _effects(data))


def _sources(root):
    modules = Path(root) / 'modules'
    if not modules.is_dir():
        return
    roots = [modules / 'gui' / 'frontend']
    roots.extend(module / '.gui' for module in sorted(modules.iterdir()) if module.is_dir())
    for folder in roots:
        if folder.is_dir():
            yield from (path for path in sorted(folder.rglob('*')) if path.is_file()
                        and path.suffix.lower() in ('.css', '.html', '.htm', '.svg'))


def check(root, _units):
    found = []
    for path in _sources(root):
        text = path.read_text(encoding='utf-8')
        lines = [0] + [match.end() for match in re.finditer('\n', text)]
        matches = _effects(text) if path.suffix.lower() == '.css' else _Styles(text, lines).effects
        for index, name in sorted(matches):
            line = bisect_right(lines, index)
            found.append(Violation(path.relative_to(root).as_posix(), line, index - lines[line - 1], RULE, name))
    return found


RULE = Rule('gui_css_effects', 'docs_ru/design/design_gui_frontend.md §3, п. 4',
            (AREA_MODULES,), 'CSS-тени и фильтры запрещены в GUI. Для теней и свечения используйте готовые спрайты',
            check)
REPO_RULES = [(RULE, check)]
