# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждения над аргументом `arguments` тула `run_process` (письмо сессии графов 02.11) — все синхронные: разбор —
работа с текстом, актов внутри нет.

Аргумент — текст «по одному аргументу на строку». Встроенные утверждения ядра видят его как одну строку, а `str.split_*`
режут по своим правилам (пустые части сохраняют), поэтому право, собранное из них, проверяло бы не тот список, что уйдёт
процессу. Здесь разбор — та же функция, что у тела тула (`process_arguments.split`): проверяется ровно argv программы.
Сами проверки элементов модуль не изобретает — их делает вложенное дерево из встроенных (`str.value_in`,
`str.starts_with`, `bool.not`, …):

- `process_arguments.each` — для каждого аргумента верно вложенное (перечень, форма, «не ключ»);
- `process_arguments.count_in_range` — число аргументов от и до;
- `process_arguments.starts_with` — первые аргументы ровно такие (закреплённые ключи программы).

Над `path` («какие программы») своего утверждения нет — это встроенное `str.value_in` над полным путём (плашка п.18:
готовое не дублировать); рекомендация — в отчёте захода. Не передан аргумент — пустой список (как у тела тула)."""
from kernel.rules import NOT_PROVIDED, AssertionParameter, kit
from modules.shell_commands.process_arguments import split

INNER = AssertionParameter('inner', 'assertion')
MIN = AssertionParameter('min', 'int', default=0)
MAX = AssertionParameter('max', 'int')
PREFIX = AssertionParameter('prefix', 'str_list')
_WHAT = ('аргументов программы', 'program arguments')


def _arguments(argument):
    """Список аргументов процесса или `None`, если значение — не текст аргументов."""
    if argument is NOT_PROVIDED or argument is None:
        return []
    if not isinstance(argument, str):
        return None
    return split(argument)


def _not_text(ctx):
    return kit.fail(ctx, 'значение — не текст аргументов программы', 'the value is not a text of program arguments')


def _items(values, inner, ctx):
    english = ctx.language == 'en'
    for index, value in enumerate(kit.limited(values, 'аргументы программы'), 1):
        yield (f'argument #{index} {value!r}' if english else f'аргумент №{index} «{value}»'), inner, value


def each(argument, ctx, inner):
    values = _arguments(argument)
    if values is None:
        return _not_text(ctx)
    return (yield from kit.quantify(_items(values, inner, ctx), inner, kit.EACH, 0, ctx, _WHAT))


def count_in_range(argument, max, min=0, ctx=None):
    values = _arguments(argument)
    if values is None:
        return _not_text(ctx)
    if min <= len(values) <= max:
        return True
    return kit.fail(ctx, f'аргументов программы {len(values)}, а нужно от {min} до {max}',
                    f'{len(values)} program arguments, {min} to {max} required')


def starts_with(argument, prefix, ctx=None):
    values = _arguments(argument)
    if values is None:
        return _not_text(ctx)
    head = values[:len(prefix)]
    if head == list(prefix):
        return True
    return kit.fail(ctx, f'первые аргументы программы — {head}, а должны быть {list(prefix)}',
                    f'the first program arguments are {head}, must be {list(prefix)}')


def _prose(ru, en):
    return {'ru': lambda params: ru.format_map(params), 'en': lambda params: en.format_map(params)}


ASSERTIONS = (
    dict(name='process_arguments.each', body=each, schema=(INNER,), sync_allowed=True,
         description='для каждого аргумента программы (по одному на строку, как их получит процесс) верно вложенное',
         prose=_prose('для каждого аргумента программы (по одному на строку) верно: {inner}',
                      'every program argument (one per line): {inner}')),
    dict(name='process_arguments.count_in_range', body=count_in_range, schema=(MAX, MIN), sync_allowed=True,
         description='число аргументов программы (по одному на строку, пустые строки не в счёт) — от min до max',
         prose=_prose('аргументов программы от {min} до {max}', 'from {min} to {max} program arguments')),
    dict(name='process_arguments.starts_with', body=starts_with, schema=(PREFIX,), sync_allowed=True,
         description='первые аргументы программы — ровно эти, в этом порядке (закреплённые ключи программы)',
         prose=_prose('первые аргументы программы — ровно {prefix}, в этом порядке',
                      'the first program arguments are exactly {prefix}, in this order')),
)
