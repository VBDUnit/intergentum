# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Одиннадцать тулов регулярных выражений (арх §7, семья регулярок) — ветки одной функции `_regex_call`: они
различаются только тем, какую функцию `tre` дёрнуть и как оформить ответ (DRY, арх §7).

Одна операция `tre` — прямой вызов движка без скрипта-обёртки (арх II.4.3). Две операции из нескольких шагов идут
так: `re_multipattern_search` — по вызову `finditer` на шаблон (ошибка одного шаблона не прячет сводку по остальным);
`re_filter_lines` — один прогон статичного кода модуля над списком строк (вызов на каждую строку стоил бы процесса
на строку)."""
from modules.typhon_light import run, state, texts
from modules.typhon_light.lib import typhon_light as lib
from modules.typhon_light.tools.common import (CONTEXT_ARGUMENT, DEFAULT_TIMEOUT, META, argument, failure_text,
                                               imported, parse_count, parse_flag, parse_flags)

#: Код `re_filter_lines` — статичный, написан модулем; данные — входами прогона.
FILTER_LINES_CODE = '[line for line in lines if (tre.search(pattern, line, flags) is None) == invert]'
PATTERNS_SEPARATOR = ';'
LINE_SEPARATOR = '\n'


def _span(snapshot, index=0):
    start, end = snapshot['spans'][index]
    return start, end


def _found(snapshot):
    start, end = _span(snapshot)
    return texts.text('found', match=snapshot['match'], start=start, end=end)


def _groups(snapshot):
    lines = [texts.text('group', name=index, value=value) for index, value in enumerate(snapshot['groups'], 1)]
    lines += [texts.text('group', name=name, value=value) for name, value in snapshot['groupdict'].items()]
    return '\n'.join(lines) if lines else texts.text('no_groups', match=snapshot['match'])


def _items(snapshots):
    lines = [texts.text('count', count=len(snapshots))]
    for index, snapshot in enumerate(snapshots, 1):
        start, end = _span(snapshot)
        lines.append(texts.text('item', index=index, match=snapshot['match'], start=start, end=end))
    return '\n'.join(lines)


async def _tre(operation, *args):
    return await run.execute(run.regex_job(operation, *args), run.PATH_TOOL)


async def _regex_call(operation, pattern=None, text=None, flags=None, replacement=None, count=None, maxsplit=None,
                      invert=None, patterns=None):
    """Общее тело тулов регулярок → текст ответа (отказы по аргументам — текстом, ошибки исполнения — текстом)."""
    mask, refusal = parse_flags(flags)
    if refusal is not None:
        return refusal
    tools = state.SETTINGS.tools
    if operation in ('re_sub', 're_transform_format'):
        limit, refusal = parse_count('count', count, tools.default_sub_count)
        if refusal is not None:
            return refusal
        result = await _tre('subn', pattern, replacement, text, limit, mask)
        if not result.ok:
            return failure_text(result.error, regex=True)
        new_text, done = result.value
        return texts.text('replaced', count=done, text=new_text)
    if operation == 're_split':
        limit, refusal = parse_count('maxsplit', maxsplit, tools.default_maxsplit)
        if refusal is not None:
            return refusal
        result = await _tre('split', pattern, text, limit, mask)
        if not result.ok:
            return failure_text(result.error, regex=True)
        lines = [texts.text('parts', count=len(result.value))]
        lines += [texts.text('part', index=index, text=part) for index, part in enumerate(result.value, 1)]
        return '\n'.join(lines)
    if operation == 're_filter_lines':
        keep_unmatched, refusal = parse_flag('invert', invert, False)
        if refusal is not None:
            return refusal
        inputs = {'lines': text.split(LINE_SEPARATOR), 'pattern': pattern, 'flags': mask, 'invert': keep_unmatched}
        result = await run.execute(run.code_job(FILTER_LINES_CODE, inputs), run.PATH_TOOL)
        if not result.ok:
            return failure_text(result.error, regex=True)
        return texts.text('lines_kept', count=len(result.value), text=LINE_SEPARATOR.join(result.value))
    if operation == 're_multipattern_search':
        items = [item for item in patterns.split(PATTERNS_SEPARATOR) if item]
        if not items:
            return texts.text('no_patterns')
        if len(items) > tools.max_patterns:
            return texts.text('too_many_patterns', count=len(items), limit=tools.max_patterns)
        lines = []
        for index, item in enumerate(items, 1):
            result = await _tre('finditer', item, text, mask)
            summary = texts.text('count', count=len(result.value)) if result.ok else failure_text(result.error, regex=True)
            lines.append(texts.text('pattern_summary', index=index, pattern=item, result=summary))
        return '\n'.join(lines)
    if operation == 're_check_syntax':
        result = await _tre('search', pattern, '', 0)
        if result.ok:
            return texts.text('syntax_ok')
        if result.error.kind == lib.ErrorKind.SYNTAX:
            return texts.text('syntax_bad', message=result.error.message)
        return failure_text(result.error, regex=True)
    if operation == 're_finditer':
        result = await _tre('finditer', pattern, text, mask)
        return _items(result.value) if result.ok else failure_text(result.error, regex=True)
    whole = operation in ('re_fullmatch', 're_validate_extract')
    result = await _tre('fullmatch' if whole else 'search', pattern, text, mask)
    if not result.ok:
        return failure_text(result.error, regex=True)
    snapshot = result.value
    if snapshot is None:
        return texts.text('not_matches_whole' if whole else 'no_match')
    if operation == 're_fullmatch':
        return texts.text('matches_whole')
    if operation == 're_search':
        return _found(snapshot)
    return _groups(snapshot)        # re_extract_groups, re_validate_extract


# --- тела: имена аргументов — схема тула; работа — `_regex_call` ---

async def re_fullmatch(pattern, text, flags=None, context=None):
    return imported([await _regex_call('re_fullmatch', pattern, text, flags)])


async def re_search(pattern, text, flags=None, context=None):
    return imported([await _regex_call('re_search', pattern, text, flags)])


async def re_extract_groups(pattern, text, flags=None, context=None):
    return imported([await _regex_call('re_extract_groups', pattern, text, flags)])


async def re_validate_extract(pattern, text, flags=None, context=None):
    return imported([await _regex_call('re_validate_extract', pattern, text, flags)])


async def re_finditer(pattern, text, flags=None, context=None):
    return imported([await _regex_call('re_finditer', pattern, text, flags)])


async def re_sub(pattern, replacement, text, count=None, flags=None, context=None):
    return imported([await _regex_call('re_sub', pattern, text, flags, replacement=replacement, count=count)])


async def re_transform_format(pattern, replacement, text, count=None, flags=None, context=None):
    return imported([await _regex_call('re_transform_format', pattern, text, flags, replacement=replacement, count=count)])


async def re_split(pattern, text, maxsplit=None, flags=None, context=None):
    return imported([await _regex_call('re_split', pattern, text, flags, maxsplit=maxsplit)])


async def re_filter_lines(pattern, text, invert=None, flags=None, context=None):
    return imported([await _regex_call('re_filter_lines', pattern, text, flags, invert=invert)])


async def re_multipattern_search(patterns, text, flags=None, context=None):
    return imported([await _regex_call('re_multipattern_search', text=text, flags=flags, patterns=patterns)])


async def re_check_syntax(pattern, context=None):
    return imported([await _regex_call('re_check_syntax', pattern)])


# --- описания ---

#: Пояснение про движок — три уровня детализации (арх §7: с перечнем возможностей / «мощнее обычного» / ничего).
ENGINE_NOTE = {
    'ru': '{{#lod}} Движок свой (tre): кроме возможностей re есть атомарные группы (?>…), притяжательные кванторы a*+, '
          'рекурсия (?R) и условные группы; притяжательные кванторы и атомарные группы дешевле на длинных текстах.'
          '{{#or}} Движок свой и мощнее обычного re.{{#or}}{{/lod}}',
    'en': '{{#lod}} Own engine (tre): besides re features it has atomic groups (?>…), possessive quantifiers a*+, '
          'recursion (?R) and conditional groups; possessive quantifiers and atomic groups are cheaper on long texts.'
          '{{#or}} Own engine, more powerful than plain re.{{#or}}{{/lod}}',
}

PATTERN = argument('pattern', 'шаблон регулярного выражения', 'regular expression pattern')
TEXT = argument('text', 'текст', 'the text')
FLAGS = argument('flags', 'флаги через запятую: IGNORECASE, MULTILINE, DOTALL, VERBOSE, ASCII (или I, M, S, X, A)',
                 'comma-separated flags: IGNORECASE, MULTILINE, DOTALL, VERBOSE, ASCII (or I, M, S, X, A)', optional=True)
REPLACEMENT = argument('replacement', 'строка замены; ссылки на группы \\1, \\g<name> допустимы',
                       'replacement string; group references \\1, \\g<name> are allowed')
COUNT = argument('count', 'сколько замен максимум (0 — все; по умолчанию — настройка модуля)',
                 'maximum number of replacements (0 — all; default — module setting)', optional=True)
MAXSPLIT = argument('maxsplit', 'сколько разбиений максимум (0 — без предела)', 'maximum number of splits (0 — no limit)',
                    optional=True)
INVERT = argument('invert', 'true — оставить строки без совпадений (по умолчанию false)',
                  'true — keep the lines without a match (default false)', optional=True)
PATTERNS = argument('patterns', 'шаблоны через «;»', 'patterns separated by «;»')

BASIC = (PATTERN, TEXT, FLAGS, CONTEXT_ARGUMENT)


def _descriptor(body, ru, en, arguments=BASIC, *, engine_note=True):
    description = {'ru': ru + (ENGINE_NOTE['ru'] if engine_note else ''), 'en': en + (ENGINE_NOTE['en'] if engine_note else '')}
    return (dict(name=body.__name__, description=description, arguments=arguments, group='regex', external=True,
                 meta=META, required=False, default_timeout=DEFAULT_TIMEOUT), body)


TOOLS = (
    _descriptor(re_fullmatch, 'Проверить, соответствует ли текст шаблону целиком.',
                'Check whether the text matches the pattern entirely.'),
    _descriptor(re_search, 'Найти первое совпадение с шаблоном в тексте и его позицию.',
                'Find the first match of the pattern in the text and its position.'),
    _descriptor(re_extract_groups, 'Извлечь группы первого совпадения: номер или имя группы → значение.',
                'Extract the groups of the first match: group number or name → value.'),
    _descriptor(re_validate_extract, 'Проверить, что весь текст соответствует шаблону, и если да — извлечь группы.',
                'Check that the whole text matches the pattern and, if so, extract the groups.'),
    _descriptor(re_finditer, 'Найти все совпадения с позициями и их число.', 'Find all matches with positions and their count.'),
    _descriptor(re_sub, 'Заменить совпадения строкой замены (ссылки на группы допустимы); вернуть новый текст и число замен.',
                'Replace matches with the replacement string (group references allowed); return the new text and the count.',
                (PATTERN, REPLACEMENT, TEXT, COUNT, FLAGS, CONTEXT_ARGUMENT)),
    _descriptor(re_transform_format, 'Преобразовать формат данных шаблоном и строкой замены — например дату dd-mm-yyyy '
                'в yyyy/mm/dd: шаблон (\\d+)-(\\d+)-(\\d+), замена \\3/\\2/\\1.',
                'Transform a data format with a pattern and a replacement — e.g. a date dd-mm-yyyy into yyyy/mm/dd: pattern '
                '(\\d+)-(\\d+)-(\\d+), replacement \\3/\\2/\\1.',
                (PATTERN, REPLACEMENT, TEXT, COUNT, FLAGS, CONTEXT_ARGUMENT)),
    _descriptor(re_split, 'Разбить текст по совпадениям шаблона.', 'Split the text at the matches of the pattern.',
                (PATTERN, TEXT, MAXSPLIT, FLAGS, CONTEXT_ARGUMENT)),
    _descriptor(re_filter_lines, 'Оставить строки текста, где есть совпадение с шаблоном (или наоборот — invert).',
                'Keep the lines of the text that contain a match (or the opposite — invert).',
                (PATTERN, TEXT, INVERT, FLAGS, CONTEXT_ARGUMENT)),
    _descriptor(re_multipattern_search, 'Посчитать совпадения нескольких шаблонов сразу — сводка по каждому.',
                'Count the matches of several patterns at once — a summary for each.',
                (PATTERNS, TEXT, FLAGS, CONTEXT_ARGUMENT)),
    _descriptor(re_check_syntax, 'Проверить корректность самого шаблона, не запуская его на данных. Ошибка в шаблоне — '
                'самая частая ошибка с регулярками: дешевле проверить шаблон здесь, чем потратить попытку на данных.',
                'Check that the pattern itself is valid without running it on data. A broken pattern is the most common '
                'regex mistake: checking it here is cheaper than wasting an attempt on the data.',
                (PATTERN, CONTEXT_ARGUMENT), engine_note=False),
)
