# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции регулярных выражений (арх §8) — по одной на операцию `tre`, имена из его же набора.

Класс — асинхронный: исполнение в отдельном процессе. Аргументы — как у питоновского `re` (позиционно, хвостовые
необязательны), флаги — числом или именами (`'IGNORECASE, MULTILINE'`), `serotonin` — свой запас вызывающего, по
умолчанию `[limits].serotonin_tools`. Возврат — значение (совпадение — словарь-снимок: `match`, `groups`,
`groupdict`, `spans`, `string`; `finditer` — список снимков). Ошибка — исключение `TyphonError` библиотеки: вид в
`.kind` (`syntax` — невалидный шаблон, `burnout` — шаблон слишком тяжёл для этих данных, …), текст в `.message`.

Функции исполнения кода нет — намеренно (арх §8: «универсальный молоток»). Вызывающий проверяет наличие модуля при
каждом обращении и честно деградирует без него (арх §8 «Обязанность вызывающего»)."""
from modules.typhon_light import flags as regex_flags
from modules.typhon_light import run
from modules.typhon_light.lib.typhon_light import language_prompt


async def _call(operation, *args, serotonin=None):
    result = await run.execute(run.regex_job(operation, *args), run.PATH_PUBLIC, serotonin=serotonin)
    return run.value_or_raise(result)


async def typhon_regex_fullmatch(pattern, text, flags=0, serotonin=None):
    return await _call('fullmatch', pattern, text, regex_flags.parse(flags), serotonin=serotonin)


async def typhon_regex_match(pattern, text, flags=0, serotonin=None):
    return await _call('match', pattern, text, regex_flags.parse(flags), serotonin=serotonin)


async def typhon_regex_search(pattern, text, flags=0, serotonin=None):
    return await _call('search', pattern, text, regex_flags.parse(flags), serotonin=serotonin)


async def typhon_regex_findall(pattern, text, flags=0, serotonin=None):
    return await _call('findall', pattern, text, regex_flags.parse(flags), serotonin=serotonin)


async def typhon_regex_finditer(pattern, text, flags=0, serotonin=None):
    return await _call('finditer', pattern, text, regex_flags.parse(flags), serotonin=serotonin)


async def typhon_regex_sub(pattern, repl, text, count=0, flags=0, serotonin=None):
    return await _call('sub', pattern, repl, text, count, regex_flags.parse(flags), serotonin=serotonin)


async def typhon_regex_subn(pattern, repl, text, count=0, flags=0, serotonin=None):
    return await _call('subn', pattern, repl, text, count, regex_flags.parse(flags), serotonin=serotonin)


async def typhon_regex_split(pattern, text, maxsplit=0, flags=0, serotonin=None):
    return await _call('split', pattern, text, maxsplit, regex_flags.parse(flags), serotonin=serotonin)


async def typhon_regex_escape(text, serotonin=None):
    return await _call('escape', text, serotonin=serotonin)


#: Имя → (функция, описание прозой) — `main.py` регистрирует по этому перечню.
FUNCTIONS = (
    ('typhon_regex_fullmatch', typhon_regex_fullmatch,
     'соответствует ли текст шаблону целиком: (pattern, text, flags=0, serotonin=None) → снимок совпадения или None'),
    ('typhon_regex_match', typhon_regex_match,
     'соответствует ли шаблону начало текста: (pattern, text, flags=0, serotonin=None) → снимок или None'),
    ('typhon_regex_search', typhon_regex_search,
     'первое совпадение где угодно: (pattern, text, flags=0, serotonin=None) → снимок или None'),
    ('typhon_regex_findall', typhon_regex_findall,
     'все совпадения: (pattern, text, flags=0, serotonin=None) → список строк (или кортежей групп)'),
    ('typhon_regex_finditer', typhon_regex_finditer,
     'все совпадения с позициями: (pattern, text, flags=0, serotonin=None) → список снимков'),
    ('typhon_regex_sub', typhon_regex_sub,
     'замена: (pattern, repl, text, count=0, flags=0, serotonin=None) → новый текст'),
    ('typhon_regex_subn', typhon_regex_subn,
     'замена с числом сделанных: (pattern, repl, text, count=0, flags=0, serotonin=None) → (текст, число)'),
    ('typhon_regex_split', typhon_regex_split,
     'разбиение по шаблону: (pattern, text, maxsplit=0, flags=0, serotonin=None) → список частей'),
    ('typhon_regex_escape', typhon_regex_escape,
     'экранировать текст как литерал шаблона: (text, serotonin=None) → строка'),
)


def get_tool_description_variable_value(keys, tool_name, argument_name, argument_constraints):
    """Только запрошенные главы. В данные рендерера попадает готовый текст."""
    values = {}
    for key in keys:
        if key.startswith('language_'):
            try:
                values[key] = language_prompt.section(key[len('language_'):])
            except KeyError:
                continue
    return values
