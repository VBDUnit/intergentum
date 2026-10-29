# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Включения файлов — разбор директив и разворот графа (арх 040 §6.3; ТЗ 1.12 §1 п.14–16, §2.3; записка §7).

Включение — предобработка ДО рендера, не подстановка движка: сборка текста из файлов — ввод-вывод по природе, а
рендер обязан оставаться синхронным. Разворот написан один раз — генератором: нужен файл — отдаёт наружу запрос
`ReadRequest(путь)` и получает запись кеша. Драйвер синхронной подстановки отвечает только из кеша (нет —
`IncludeNotCachedError`, на диск ни шагу), асинхронный — из кеша или актом `fs.file.*` от имени вызывающего
(затенение модулем файлов даёт виртуальные диски и права по родословной даром).

Директивы `@путь` — как в Claude Code (обратная совместимость: навык, написанный для него, у нас работает как
есть): в любом месте строки; путь — до неэкранированного пробельного символа, `\\ ` — пробел в пути; путь в
кавычках — не директива; внутри ```/~~~-блоков и `кода` — не директивы; `@~/` — домашний каталог. Где эталон
молчит, правило наше (вердикт архитектора к отчёту 1.12): `@` — директива только в начале строки, после пробела
или таба (иначе `user@host` стал бы включением); хвостовые `.,;:!?` отрезаются (путь в конце фразы).
"""
import dataclasses
import os
import re

from kernel.includes.errors import IncludeCycleError, IncludeLimitError, IncludeMissingError, IncludeOutsideRootError
from kernel.lib.paths import is_absolute_path, sanitize_path

#: Прозаическая директива — отдельной строкой, регистр не важен (статичный шаблон из кода).
_PROSE = re.compile(r'^[ \t]*#[ \t]*(?:read before|прочитай сначала)[ \t]+(\S.*?)[ \t]*$', re.IGNORECASE)
_FENCE = re.compile(r'^[ \t]*(```|~~~)')
_TRAILING = '.,;:!?'
#: Что может стоять перед `@` директивы: пробел и таб (вердикт к отчёту 1.12); прочие пробельные — нет.
_BEFORE_DIRECTIVE = ' \t'
_BUILDING = 'building'
_DONE = 'done'


@dataclasses.dataclass(frozen=True, slots=True)
class ReadRequest:
    """Запрос файла; `root` — корень, внутри которого драйвер проверяет символические ссылки на пути (`None` — нет)."""
    path: str
    root: str | None = None


class _State:
    __slots__ = ('options', 'graph', 'files', 'home', 'root')

    def __init__(self, options, home, root):
        self.options = options
        self.graph = {}
        self.files = set()
        self.home = home                # () → домашний каталог или None; зовётся только для `@~/`
        self.root = root                # очищенный абсолютный корень или None


def _directive_end(line, start):
    """Конец пути директивы, начинающейся с `@` в `start`, и сам путь (с раскрытым `\\ `)."""
    chars = []
    i = start + 1
    while i < len(line):
        char = line[i]
        if char == '\\' and i + 1 < len(line) and line[i + 1] == ' ':
            chars.append(' ')
            i += 2
            continue
        if char.isspace():
            break
        chars.append(char)
        i += 1
    path = ''.join(chars)
    stripped = path.rstrip(_TRAILING)
    return i - (len(path) - len(stripped)), stripped


def _inline_pieces(line):
    """Строка → куски: текст и директивы `('@', путь)`; внутри `кода` директив нет."""
    pieces = []
    text_start = 0
    i = 0
    while i < len(line):
        char = line[i]
        if char == '`':
            run = len(line) - len(line[i:].lstrip('`'))
            ticks = '`' * run
            close = line.find(ticks, i + run)
            i = len(line) if close < 0 else close + run
            continue
        if char == '@' and (i == 0 or line[i - 1] in _BEFORE_DIRECTIVE) and i + 1 < len(line) \
                and not line[i + 1].isspace() and line[i + 1] not in '"\'':
            end, path = _directive_end(line, i)
            if path:
                pieces.append(line[text_start:i])
                pieces.append(('@', path))
                i = text_start = end
                continue
        i += 1
    pieces.append(line[text_start:])
    return pieces


def _resolve(state, path, base_dir):
    if path.startswith('~/') or path.startswith('~\\'):
        home = state.home()
        if home is None:
            raise IncludeMissingError(f'включение {path!r}: домашний каталог неизвестен (нет HOME / USERPROFILE)')
        path = os.path.join(home, path[2:])
    elif not is_absolute_path(path):
        path = os.path.join(base_dir, path)
    return sanitize_path(path)


def _marker_missing(path):
    return f'[файл не найден: {path}]'


def _marker_outside(path):
    return f'[файл вне корня: {path}]'


def inside_root(path, root):
    """Путь (очищенный, абсолютный) — сам корень или внутри него; сравнение строк, без похода на диск."""
    base = root.rstrip('/\\')
    return path == root or (path.startswith(base) and path[len(base):len(base) + 1] in ('/', '\\'))


def _outside(state, path):
    if state.options.on_missing == 'error':
        raise IncludeOutsideRootError(f'включение {path}: вне корня {state.root} — файл не читается')
    return _marker_outside(path)


def _include(state, path, depth, stack):
    """Развёрнутый текст файла `path` на глубине `depth` (генератор)."""
    options = state.options
    if depth > options.max_depth:
        raise IncludeLimitError(f'включение {path}: глубина {depth} больше max_depth = {options.max_depth} '
                                f'(цепочка: {" → ".join(stack + [path])})')
    status = state.graph.get(path)
    if status == _BUILDING:
        chain = ' → '.join(stack[stack.index(path):] + [path])
        if options.on_cycle == 'error':
            raise IncludeCycleError(f'циклическая зависимость включений: {chain}')
        return '' if options.on_cycle == 'empty' else f'[циклическая зависимость: {chain}]'
    if status == _DONE and options.include_once:
        return ''
    if state.root is not None and not inside_root(path, state.root):
        return _outside(state, path)
    entry = yield ReadRequest(path, state.root)
    if entry.outside:
        return _outside(state, path)
    if entry.exists and entry.size > options.max_include_bytes:
        raise IncludeLimitError(f'файл включения {path}: {entry.size} байт больше max_include_bytes = '
                                f'{options.max_include_bytes}')
    if not entry.exists:
        if options.on_missing == 'error':
            raise IncludeMissingError(f'файл включения не найден: {path}')
        return _marker_missing(path)
    state.files.add(path)
    if len(state.files) > options.max_files:
        raise IncludeLimitError(f'файлов включений больше max_files = {options.max_files}')
    state.graph[path] = _BUILDING
    stack.append(path)
    try:
        text = yield from _expand(state, entry.text, os.path.dirname(path), depth, stack)
    finally:
        stack.pop()
    state.graph[path] = _DONE
    return text


def _expand(state, text, base_dir, depth, stack):
    """Развёрнутый текст (генератор): директивы заменены содержимым файлов, код не тронут."""
    out = []
    fence = None
    lines = text.split('\n')
    carriage = ''
    for index, line in enumerate(lines):
        if index:
            out.append(carriage + '\n')
        # Перевод строки Windows: `\r` — часть разделителя строк, а не текста строки (иначе он попал бы в путь).
        carriage = '\r' if line.endswith('\r') else ''
        line = line[:-1] if carriage else line
        opener = _FENCE.match(line)
        if fence is not None:
            out.append(line)
            if opener and opener.group(1) == fence:
                fence = None
            continue
        if opener:
            fence = opener.group(1)
            out.append(line)
            continue
        prose = _PROSE.match(line)
        if prose:
            out.append((yield from _include(state, _resolve(state, prose.group(1), base_dir), depth + 1, stack)))
            continue
        for piece in _inline_pieces(line):
            if isinstance(piece, tuple):
                out.append((yield from _include(state, _resolve(state, piece[1], base_dir), depth + 1, stack)))
            else:
                out.append(piece)
    out.append(carriage)
    result = ''.join(out)
    if len(result.encode('utf-8')) > state.options.max_total_bytes:
        raise IncludeLimitError(f'результат включений больше max_total_bytes = {state.options.max_total_bytes} байт')
    return result


def expand(state, text, base_dir):
    """Генератор разворота текста; отдаёт `ReadRequest`, возвращает текст."""
    return (yield from _expand(state, text, base_dir, 0, []))


def expand_file(state, path):
    """Генератор разворота файла `path` целиком (сам файл — корень графа, глубина 0)."""
    return (yield from _include(state, sanitize_path(path), 0, []))


def new_state(options, home, root=None):
    return _State(options, home, root)
