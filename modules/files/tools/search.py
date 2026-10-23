# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тул поиска (арх §7, группа `file_search`): `search_files` — файлы и папки по имени и/или содержимому, режимы
`text` (подстрока), `glob` (маска `globbing`), `regex` (только TyphonRegex модуля `typhon_light` по обязательной
процедуре 060; нет модуля — честный отказ: `re` с шаблоном агента в системе не существует).

Обход — в глубину стеком (без рекурсии), записи папок — асинхронными двойниками актов. Потолки: глубина, число
просмотренных имён и файлов содержимого, время — секундомером ядра (пауза мира его замораживает, `tools` §8 п.8),
число найденного. Упёрлись в потолок — ответ говорит, в какой. Ничего не нашлось по имени — похожие имена из
просмотренного (`fuzzy`). Содержимое — текстовые файлы по детекту образца, в кодировке файла.

Регулярка — построчно, как у grep: строки (имена папки или строки файла) идут в TyphonLight кусками до
`REGEX_CHUNK` знаков одним текстом, совпадение засчитывается строке, только если не пересекает её границу. Кусками —
потому что снимок совпадения TyphonLight несёт копию всего текста: файл целиком с сотней совпадений — сотня копий
через границу процесса; по одной строке — сотни тысяч запусков."""
import bisect

from kernel.modules.model import FUNCTION_ASYNC
from modules.files import fuzzy, globbing, state, texts, textio
from modules.files.tools import paths as pathing
from modules.files.tools import textfile
from modules.files.tools.common import (GROUP_SEARCH, RESTART, TIMEOUT_HEAVY, argument, as_bool, as_choice, as_int,
                                        context_argument, joined, refuse, tool)

MODES = ('text', 'glob', 'regex')
FORMATS = ('name', 'line', 'fragment')
#: Длина фрагмента формата `fragment` по умолчанию (знаков вокруг совпадения с каждой стороны): `fragment:N` — своя.
FRAGMENT_SIZE = 40
TYPHON = 'typhon_light'
TYPHON_FINDITER = 'typhon_regex_finditer'
#: Флаги регулярки TyphonLight именами (`flags` его публичных функций).
REGEX_IGNORECASE = 'IGNORECASE'
REGEX_MULTILINE = 'MULTILINE'
ALL_TEXT = '*text'
#: Кусок текста одного вызова регулярки (знаков): потолок копии текста в каждом снимке совпадения.
REGEX_CHUNK = 8192


class _Limits:
    """Потолки одного поиска и счётчики по ходу."""

    def __init__(self, depth, names, contents, seconds, results):
        self.depth = depth
        self.names = names
        self.contents = contents
        self.watch = state.CTX.kernel_create_stopwatch_atomic(seconds)
        self.seconds = seconds
        self.results = results          # ищется на одно больше: был ли ещё хоть один сверх потолка
        self.seen_names = 0
        self.seen_contents = 0
        self.hit = None                  # ключ текста потолка, в который упёрлись

    def stop(self, key):
        self.hit = key


class _Matcher:
    """Сравнение строки с запросом по режиму. Регулярка — в TyphonLight (асинхронно); текст и маска — здесь."""

    def __init__(self, query, mode, case_sensitive, whole_word):
        self.query = query
        self.mode = mode
        self.case_sensitive = case_sensitive
        self.whole_word = whole_word
        self.folded = query if case_sensitive else query.casefold()

    def _flags(self, multiline):
        names = ([] if self.case_sensitive else [REGEX_IGNORECASE]) + ([REGEX_MULTILINE] if multiline else [])
        return ', '.join(names) or 0

    def text_spans(self, line):
        """Совпадения в строке режимов `text`/`glob` → список (начало, конец)."""
        if self.mode == 'glob':
            return [(0, len(line))] if globbing.matches(line, self.query, self.case_sensitive) else []
        haystack = line if self.case_sensitive else line.casefold()
        spans = []
        start = haystack.find(self.folded)
        while start >= 0 and self.folded:
            end = start + len(self.folded)
            if not self.whole_word or fuzzy.word_inside(self.folded, haystack[max(0, start - 1):end + 1]):
                spans.append((start, end))
            start = haystack.find(self.folded, end)
        return spans

    async def _finditer(self, text):
        """Совпадения регулярки в тексте (`MULTILINE`) → список (начало, конец); процедура 060 на каждый вызов."""
        ctx = state.CTX
        if not ctx.kernel_module_exists_atomic(TYPHON):
            raise refuse('regex_unavailable')
        functions = {item.name: item for item in ctx.kernel_get_module_public_functions_atomic(TYPHON)}
        finditer = functions.get(TYPHON_FINDITER)
        if finditer is None or finditer.function_class != FUNCTION_ASYNC:
            raise refuse('regex_unavailable')
        pattern = self.query if not self.whole_word else rf'\b(?:{self.query})\b'
        try:
            found = await ctx.kernel_call_module_function_async(TYPHON, TYPHON_FINDITER, pattern, text,
                                                                self._flags(True))
        except Exception as error:      # CANON-QUESTION: класс ошибки TyphonLight чужому модулю не назвать (импорт
            kind = getattr(error, 'kind', None)            # чужого модуля запрещён) — узнаём его по полям `kind` и
            message = getattr(error, 'message', None)      # `message`; иное — не наше, летит дальше
            if not isinstance(kind, str) or not isinstance(message, str):
                raise
            raise refuse('regex_error', pattern=self.query, reason=message) from None
        return [tuple(item['spans'][0]) for item in found]

    async def spans(self, lines):
        """Совпадения в строках → список (номер строки, начало, конец) по порядку."""
        if self.mode != 'regex':
            return [(number, start, end) for number, line in enumerate(lines)
                    for start, end in self.text_spans(line)]
        out = []
        first = 0
        while first < len(lines):
            last = first
            size = len(lines[first])
            while last + 1 < len(lines) and size + 1 + len(lines[last + 1]) <= REGEX_CHUNK:
                last += 1
                size += 1 + len(lines[last])
            chunk = lines[first:last + 1]
            starts = _line_starts(chunk)
            for start, end in await self._finditer('\n'.join(chunk)):
                index = bisect.bisect_right(starts, start) - 1
                if end <= starts[index] + len(chunk[index]):        # через границу строки — не совпадение строки
                    out.append((first + index, start - starts[index], end - starts[index]))
            first = last + 1
        return out


def _line_starts(lines):
    """Начала строк в тексте `'\n'.join(lines)` (с нуля)."""
    starts = []
    position = 0
    for line in lines:
        starts.append(position)
        position += len(line) + 1
    return starts


async def _names_matching(matcher, names):
    """Индексы имён, совпавших с запросом (по порядку, без повторов)."""
    chosen = []
    for number, _start, _end in await matcher.spans(names):
        if not chosen or chosen[-1] != number:
            chosen.append(number)
    return chosen


def _content_ok(entry, patterns, max_size):
    if entry.size is not None and entry.size > max_size:
        return False
    return patterns is None or globbing.any_matches(entry.name, patterns, state.PLATFORM not in ('win32', 'darwin'))


async def _content_hits(path, matcher, out_format, context_lines, fragment):
    """Строки файла с совпадениями → тексты строк ответа; бинарный (по образцу) — `None`."""
    data = await textfile.read_window(path, 0, state.SETTINGS.tools.search_content_max_size)
    if textio.looks_binary(data[:state.SETTINGS.binary.probe_size]):
        return None
    lines = textio.decode(data).text.splitlines()
    hits = await matcher.spans(lines)
    out = []
    shown = set()
    for number, start, end in hits:
        if out_format == 'name':
            return [path] if hits else []
        if number in shown:
            continue
        shown.add(number)
        if out_format == 'fragment':
            line = lines[number]
            piece = line[max(0, start - fragment):end + fragment]
            out.append(f'{path}:{number + 1}: {piece}')
            continue
        for around in range(max(0, number - context_lines), min(len(lines), number + context_lines + 1)):
            marker = ':' if around == number else '-'
            out.append(f'{path}:{around + 1}{marker} {lines[around]}')
    return out


async def search_files(query, mode=None, path=None, check_dirs=None, check_files=None, check_content=None,
                       content_ext=None, content_max_size=None, case_sensitive=None, whole_word=None,
                       recursive=None, max_depth=None, max_scan=None, max_seconds=None, max_results=None,
                       out_format=None, context_lines=None, context=None, file_pattern=None, include=None):
    settings = state.SETTINGS.tools
    chosen_mode = as_choice('mode', mode if mode is not None else 'text', MODES)
    names_dirs = as_bool('check_dirs', check_dirs) if check_dirs is not None else True
    names_files = as_bool('check_files', check_files) if check_files is not None else True
    by_content = as_bool('check_content', check_content) if check_content is not None else False
    sensitive = as_bool('case_sensitive', case_sensitive) if case_sensitive is not None else False
    word = as_bool('whole_word', whole_word) if whole_word is not None else False
    deep = as_bool('recursive', recursive) if recursive is not None else True
    depth = as_int('max_depth', max_depth if max_depth is not None else settings.search_max_depth, low=1, high=64)
    size_limit = as_int('content_max_size', content_max_size if content_max_size is not None
                        else settings.search_content_max_size, low=1)
    scan_default = settings.search_max_scan_content if by_content else settings.search_max_scan_names
    scan = as_int('max_scan', max_scan if max_scan is not None else scan_default, low=1)
    seconds = as_int('max_seconds', max_seconds if max_seconds is not None else settings.search_max_seconds, low=1)
    results_default = settings.search_content_max_results if by_content else settings.search_max_results
    results = as_int('max_results', max_results if max_results is not None else results_default, low=1)
    format_text = str(out_format if out_format is not None else ('line' if by_content else 'name')).strip()
    format_name, _colon, size_text = format_text.partition(':')
    chosen_format = as_choice('out_format', format_name, FORMATS)
    fragment = as_int('out_format', size_text, low=1) if size_text else FRAGMENT_SIZE
    around = as_int('context_lines', context_lines if context_lines is not None else 0, low=0)
    extensions = next((value for value in (content_ext, file_pattern, include) if value is not None),
                      settings.search_content_ext)
    patterns = None if str(extensions).strip() == ALL_TEXT else globbing.split_patterns(str(extensions)) or None
    if not str(query):
        raise refuse('query_empty')
    matcher = _Matcher(str(query), chosen_mode, sensitive, word)
    located = await pathing.locate_async(path if path is not None else '.', pathing.READ, 'path')
    root = located.path.rstrip('/') or '/'
    limits = _Limits(depth if deep else 1, scan if not by_content else settings.search_max_scan_names, scan, seconds,
                     results)
    found = []
    seen = []
    stack = [(root, 1)]
    while stack and limits.hit is None:
        folder, level = stack.pop()
        try:
            listed = sorted(await textfile.entries(folder), key=lambda entry: entry.name.casefold())
        except (PermissionError, FileNotFoundError, NotADirectoryError):
            continue
        children = []
        candidates = []
        for entry in listed:
            limits.seen_names += 1
            if limits.seen_names > limits.names:
                limits.stop('search_cut_scan')
                break
            full = (folder.rstrip('/') + '/' + entry.name) if folder != '/' else '/' + entry.name
            if entry.is_dir:
                children.append(full)
            if not by_content and ((entry.is_dir and names_dirs) or (not entry.is_dir and names_files)):
                candidates.append((entry, full))
            elif by_content and not entry.is_dir and _content_ok(entry, patterns, size_limit):
                candidates.append((entry, full))
        if not by_content:
            seen.extend(entry.name for entry, _full in candidates)
            for index in await _names_matching(matcher, [entry.name for entry, _full in candidates]):
                entry, full = candidates[index]
                found.append(full + ('/' if entry.is_dir else ''))
                if len(found) > limits.results:
                    limits.stop('search_cut_results')
                    break
        else:
            for entry, full in candidates:
                if limits.watch.expired:
                    limits.stop('search_cut_time')
                    break
                limits.seen_contents += 1
                if limits.seen_contents > limits.contents:
                    limits.stop('search_cut_scan')
                    break
                try:
                    hits = await _content_hits(full, matcher, chosen_format, around, fragment)
                except (PermissionError, FileNotFoundError, IsADirectoryError):
                    continue
                if hits:
                    found.append('\n'.join(hits) if chosen_format != 'name' else full)
                    if len(found) > limits.results:
                        limits.stop('search_cut_results')
                        break
        if limits.watch.expired and limits.hit is None:
            limits.stop('search_cut_time')
        if level < limits.depth:
            stack.extend((child, level + 1) for child in reversed(children))
    found = found[:limits.results]              # на одно больше потолка — знак, что найдено не всё
    tail = None
    if limits.hit is not None:
        tail = texts.text(limits.hit, results=limits.results, scan=scan, seconds=limits.seconds)
    if not found:
        similar = ()
        if not by_content and chosen_mode == 'text':
            fuzzy_settings = state.SETTINGS.fuzzy
            similar = fuzzy.pick(str(query), sorted(set(seen)), fuzzy_settings.threshold, fuzzy_settings.margin,
                                 fuzzy_settings.suggest_count).similar
        nothing = texts.text('search_similar', names=', '.join(f'«{name}»' for name in similar)) if similar else \
            texts.text('search_nothing')
        return joined(located.note, nothing, tail)
    return joined(located.note, '\n'.join(found), tail)


def descriptors():
    settings = state.SETTINGS.tools
    flag = 'true или false'
    flag_en = 'true or false'
    return (
        tool(search_files, GROUP_SEARCH, 'Найти файлы и папки по имени и/или строки по содержимому: подстрока '
             '(text), маска * ? [..] (glob) или регулярное выражение (regex). Ответ: пути или «путь:строка: текст».',
             'Find files and folders by name and/or lines by content: a substring (text), a * ? [..] mask (glob) or '
             'a regular expression (regex). The answer: paths or «path:line: text».',
             (argument('query', 'что ищем', 'what to find'),
              argument('mode', 'text, glob или regex', 'text, glob or regex', optional=True, default='text'),
              argument('path', 'где искать (по умолчанию — рабочая папка)', 'where to search (the working folder '
                       'by default)', optional=True),
              argument('check_dirs', 'искать среди папок: ' + flag, 'match folders: ' + flag_en, optional=True,
                       default=True),
              argument('check_files', 'искать среди файлов: ' + flag, 'match files: ' + flag_en, optional=True,
                       default=True),
              argument('check_content', 'искать по содержимому: ' + flag, 'search the content: ' + flag_en,
                       optional=True, default=False),
              argument('content_ext', 'маски файлов для содержимого через «;» (*text — все текстовые)',
                       'file masks for the content, «;»-separated (*text — all text files)', optional=True,
                       default=settings.search_content_ext),
              argument('content_max_size', 'файлы больше (байт) не читаются', 'files above this (bytes) are not read',
                       optional=True, default=settings.search_content_max_size),
              argument('case_sensitive', 'учитывать регистр: ' + flag, 'case sensitive: ' + flag_en, optional=True,
                       default=False),
              argument('whole_word', 'слово целиком: ' + flag, 'whole word: ' + flag_en, optional=True,
                       default=False),
              argument('recursive', 'во вложенных папках: ' + flag, 'in nested folders: ' + flag_en, optional=True,
                       default=True),
              argument('max_depth', 'глубина 1–64', 'depth 1–64', optional=True, default=settings.search_max_depth),
              argument('max_scan', 'сколько просмотреть (имён; при check_content — файлов)',
                       'how many to look at (names; with check_content — files)', optional=True),
              argument('max_seconds', 'сколько секунд искать', 'how many seconds to search', optional=True,
                       default=settings.search_max_seconds),
              argument('max_results', 'сколько найти', 'how many to find', optional=True),
              argument('out_format', 'name, line или fragment[:знаков]', 'name, line or fragment[:characters]',
                       optional=True),
              argument('context_lines', 'строк вокруг совпадения (как grep -C)',
                       'lines around a match (like grep -C)', optional=True, default=0),
              context_argument(),
              argument('file_pattern', 'то же, что content_ext', 'same as content_ext', optional=True),
              argument('include', 'то же, что content_ext', 'same as content_ext', optional=True)),
             reading=True, contract=RESTART, timeout=TIMEOUT_HEAVY,
             compress='Из результатов поиска {{query}} оставь только то, что нужно для: {{context}}'),
    )
