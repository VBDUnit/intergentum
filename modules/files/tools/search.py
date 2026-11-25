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
from modules.files import fuzzy, globbing, state, texts, textio, tree_scan
from modules.files.tools import paths as pathing
from modules.files.tools import textfile
from modules.files.tools.common import (GROUP_SEARCH, RESTART, TIMEOUT_HEAVY, argument, as_bool, as_choice, as_int,
                                        context_argument, joined, refuse, tool)

MODES = ('text', 'word', 'glob', 'regex')
#: Где искать: имена файлов и папок, только файлов, только папок; строки содержимого; файлы с совпадением в содержимом.
SCOPES = ('names', 'files', 'folders', 'content', 'content_files')
#: Строка шире экрана (знаков) показывается куском вокруг совпадения: минифицированный файл — одна строка на
#: мегабайт, целиком в ответе она бесполезна.
LINE_SHOWN = 192
#: Знаков вокруг совпадения с каждой стороны в куске длинной строки.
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


def _shown(line, start, end):
    """Строка ответа: целиком, а шире `LINE_SHOWN` — кусок вокруг совпадения с многоточиями."""
    if len(line) <= LINE_SHOWN:
        return line
    left = max(0, start - FRAGMENT_SIZE)
    right = min(len(line), end + FRAGMENT_SIZE)
    return ('…' if left else '') + line[left:right] + ('…' if right < len(line) else '')


async def _content_hits(path, matcher, out_format, context_lines):
    """Строки файла с совпадениями → тексты строк ответа; бинарный (по образцу) — `None`."""
    data = await textfile.read_window(path, 0, state.SETTINGS.tools.search_content_max_size)
    if textio.looks_binary(data[:state.SETTINGS.binary.probe_size]):
        return None
    lines = textio.decode(data).text.splitlines()
    hits = await matcher.spans(lines)
    if out_format == 'name':
        return [path] if hits else []
    out = []
    shown = set()
    for number, start, end in hits:
        if number in shown:
            continue
        shown.add(number)
        for around in range(max(0, number - context_lines), min(len(lines), number + context_lines + 1)):
            marker = ':' if around == number else '-'
            text = _shown(lines[around], start, end) if around == number else _shown(lines[around], 0, 0)
            out.append(f'{path}:{around + 1}{marker} {text}')
    return out


def _case_sensitive(query, mode):
    """Регистр по запросу, как smart case у ripgrep и vim: есть заглавная буква — учитывается, нет — не учитывается.
    В регулярке буква после `\\` — класс или экранирование (`\\S`, `\\D`), а не буква запроса."""
    escaped = False
    for char in query:
        if mode == 'regex' and escaped:
            escaped = False
            continue
        if mode == 'regex' and char == '\\':
            escaped = True
            continue
        if char.isupper():
            return True
    return False


async def search_files(query, path=None, scope=None, mode=None, include=None, max_results=None, context_lines=None,
                       context=None):
    settings = state.SETTINGS.tools
    chosen_scope = as_choice('scope', scope if scope is not None else 'names', SCOPES)   # у файла — `_in_file`
    chosen_mode = as_choice('mode', mode if mode is not None else 'text', MODES)
    by_content = chosen_scope in ('content', 'content_files')
    names_dirs = chosen_scope in ('names', 'folders')
    names_files = chosen_scope in ('names', 'files')
    word = chosen_mode == 'word'
    match_mode = 'text' if word else chosen_mode
    sensitive = _case_sensitive(str(query), chosen_mode)
    depth = settings.search_max_depth
    size_limit = settings.search_content_max_size
    scan = settings.search_max_scan_content if by_content else settings.search_max_scan_names
    seconds = settings.search_max_seconds
    results_default = settings.search_content_max_results if by_content else settings.search_max_results
    results = as_int('max_results', max_results if max_results is not None else results_default, low=1)
    chosen_format = 'name' if chosen_scope == 'content_files' else 'line'
    around = as_int('context_lines', context_lines if context_lines is not None else 0, low=0)
    extensions = include if include is not None else settings.search_content_ext
    patterns = None if str(extensions).strip() == ALL_TEXT else globbing.split_patterns(str(extensions)) or None
    if not str(query):
        raise refuse('query_empty')
    matcher = _Matcher(str(query), match_mode, sensitive, word)
    located = await pathing.locate_async(path if path is not None else '.', pathing.READ)
    target = await textfile.info(located.path)
    if target is not None and not target.is_dir:
        return await _in_file(located.path, target, scope, chosen_scope, matcher, around, max_results)
    root = located.path
    limits = _Limits(depth, scan if not by_content else settings.search_max_scan_names, scan, seconds,
                     results)
    found = []
    seen = []
    excluded = 0
    stack = [(root, 1)]
    while stack and limits.hit is None:
        if limits.watch.expired:
            limits.stop('search_cut_time')
            break
        folder, level = stack.pop()
        if settings.respect_search_excludes and (await tree_scan.folder_mark(folder)).exclude_from_file_search:
            if level == 1:
                return texts.text('search_excluded_root', path=located.path)
            excluded += 1
            continue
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
                    hits = await _content_hits(full, matcher, chosen_format, around)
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
    if excluded:
        tail = joined(texts.text('search_excluded_folders', count=excluded), tail)
    if not found:
        similar = ()
        if not by_content and match_mode == 'text':
            fuzzy_settings = state.SETTINGS.fuzzy
            similar = fuzzy.pick(str(query), sorted(set(seen)), fuzzy_settings.threshold, fuzzy_settings.margin,
                                 fuzzy_settings.suggest_count).similar
        nothing = texts.text('search_similar', names=', '.join(f'«{name}»' for name in similar)) if similar else \
            texts.text('search_nothing')
        return joined(nothing, tail)
    return joined('\n'.join(found), tail)


async def _in_file(path, found, scope, chosen_scope, matcher, around, max_results):
    """Путь — файл: ищется его содержимое, как у grep (трасса `marrow` 09.11: файл листался как папка, ошибка «не
    папка» глоталась, агент получал «ничего не найдено»). Без `scope` — строки содержимого; поиск по именам в файле —
    честный отказ, а не пустой ответ."""
    if scope is None:
        chosen_scope = 'content'
    elif chosen_scope not in ('content', 'content_files'):
        raise refuse('search_names_in_file', path=path)
    settings = state.SETTINGS.tools
    results = as_int('max_results', max_results if max_results is not None else settings.search_content_max_results,
                     low=1)
    hits = await _content_hits(path, matcher, 'name' if chosen_scope == 'content_files' else 'line', around)
    if hits is None:
        raise refuse('search_binary_file', path=path)
    tail = None
    if len(hits) > results:
        hits = hits[:results]
        tail = texts.text('search_cut_results', results=results)
    elif found.size is not None and found.size > settings.search_content_max_size:
        tail = texts.text('search_file_cut', path=path, size=settings.search_content_max_size)
    if not hits:
        return joined(texts.text('search_nothing'), tail)
    return joined('\n'.join(hits), tail)


def descriptors():
    return (
        tool(search_files, GROUP_SEARCH, 'Найти файлы и папки по имени или строки по содержимому: подстрока (text), '
             'слово целиком (word), маска * ? [..] (glob) или регулярное выражение (regex). Регистр учитывается, '
             'только если в запросе есть заглавная буква. По умолчанию пропускает содержимое папок, исключённых '
             'через .folder.toml. Ответ: пути или «путь:строка: текст».',
             'Find files and folders by name or lines by content: a substring (text), a whole word (word), a * ? [..] '
             'mask (glob) or a regular expression (regex). Case matters only when the query has a capital letter. '
             'By default, skips the contents of folders excluded through .folder.toml. The answer: paths or '
             '«path:line: text».',
             (argument('query', 'что ищем', 'what to find'),
              argument('path', 'где искать (по умолчанию — рабочая папка)', 'where to search (the working folder '
                       'by default)', optional=True),
              argument('scope', 'names — имена файлов и папок, files — только файлов, folders — только папок, '
                       'content — строки содержимого, content_files — файлы, где есть совпадение; по умолчанию: '
                       'path — папка → names, path — файл → content (строки этого файла, как grep)',
                       'names — file and folder names, files — file names only, folders — folder names only, '
                       'content — lines of the content, content_files — the files that have a match; by default: '
                       'path is a folder → names, path is a file → content (lines of that file, like grep)',
                       optional=True),
              argument('mode', 'text, word, glob или regex', 'text, word, glob or regex', optional=True,
                       default='text'),
              argument('include', 'для содержимого — маски файлов через «;» (*text — все текстовые)',
                       'for the content — file masks, «;»-separated (*text — all text files)', optional=True,
                       default=state.SETTINGS.tools.search_content_ext),
              argument('max_results', 'сколько найти', 'how many to find', optional=True),
              argument('context_lines', 'для содержимого — строк вокруг совпадения (как grep -C)',
                       'for the content — lines around a match (like grep -C)', optional=True, default=0),
              context_argument()),
             reading=True, contract=RESTART, timeout=TIMEOUT_HEAVY,
             compress='Из результатов поиска {{query}} оставь только то, что нужно для: {{context}}'),
    )
