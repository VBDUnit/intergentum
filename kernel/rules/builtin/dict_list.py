# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Встроенные `dict.*`, `list.*` (каталог 042_builtin §10–§11).

Квантификаторы — `kit.quantify` над элементами (ключами, значениями); статистика — `statistics` stdlib над
числами (не число в списке — провал с причиной); производные списки — под лимитом элементов концепта 042.
"""
import statistics

from kernel.rules import kit, reasons
from kernel.rules.builtin._base import P, composite, expect, in_range, is_num, is_str, leaf

# --- dict ---


def _is_dict(value):
    return isinstance(value, dict)


@leaf('dict.size_in_range', (P('min', 'int'), P('max', 'int')), 'в словаре от {min} до {max} элементов',
      'the dictionary has from {min} to {max} items')
def dict_size_in_range(argument, **bounds):
    if not _is_dict(argument):
        return expect('dict', argument)
    return in_range(len(argument), bounds['min'], bounds['max'])


def _keys(argument, inner, ctx):
    english = ctx.language == 'en'
    for key in argument:
        yield (f'key {reasons.short_repr(key, 40)}' if english else f'ключ {reasons.short_repr(key, 40)}'), inner, key


def _values(argument, inner, ctx):
    english = ctx.language == 'en'
    for key, value in argument.items():
        label = reasons.short_repr(key, 40)
        yield (f'value of {label}' if english else f'значение {label}'), inner, value


def _dict_quantifier(name, mode, items, what, ru, en, with_n=False):
    schema = ((P('n', 'int'),) if with_n else ()) + (P('inner', 'assertion'),)

    @composite(name, schema, ru, en)
    def body(argument, ctx, inner, n=0):
        if not _is_dict(argument):
            return kit.fail(ctx, 'ожидался словарь', 'a dictionary was expected')
        return (yield from kit.quantify(items(argument, inner, ctx), inner, mode, n, ctx, what))
    return body


_KEYS = ('ключей словаря', 'dictionary keys')
_VALUES = ('значений словаря', 'dictionary values')
dict_each_key = _dict_quantifier('dict.each_key', kit.EACH, _keys, _KEYS, 'для каждого ключа словаря верно: {inner}',
                                 'for every dictionary key: {inner}')
dict_at_least_n_keys = _dict_quantifier('dict.at_least_n_keys', kit.AT_LEAST, _keys, _KEYS,
                                        'хотя бы для {n} ключей словаря верно: {inner}',
                                        'for at least {n} dictionary keys: {inner}', with_n=True)
dict_no_key = _dict_quantifier('dict.no_key', kit.NONE, _keys, _KEYS, 'ни для одного ключа словаря не верно: {inner}',
                               'for no dictionary key: {inner}')
dict_each_value = _dict_quantifier('dict.each_value', kit.EACH, _values, _VALUES,
                                   'для каждого значения словаря верно: {inner}', 'for every dictionary value: {inner}')
dict_at_least_n_values = _dict_quantifier('dict.at_least_n_values', kit.AT_LEAST, _values, _VALUES,
                                          'хотя бы для {n} значений словаря верно: {inner}',
                                          'for at least {n} dictionary values: {inner}', with_n=True)
dict_no_value = _dict_quantifier('dict.no_value', kit.NONE, _values, _VALUES,
                                 'ни для одного значения словаря не верно: {inner}', 'for no dictionary value: {inner}')


def _lookup(argument, key):
    try:
        return key in argument, argument.get(key)
    except TypeError:
        return False, None


@leaf('dict.has_key', (P('key'),), 'в словаре есть ключ «{key}»', 'the dictionary has key «{key}»')
def dict_has_key(argument, key):
    if not _is_dict(argument):
        return expect('dict', argument)
    return _lookup(argument, key)[0]


@composite('dict.value_asserts', (P('key'), P('inner', 'assertion')), 'для значения по ключу «{key}» верно: {inner}',
           'for the value of key «{key}»: {inner}')
def dict_value_asserts(argument, ctx, key, inner):
    if not _is_dict(argument):
        return kit.fail(ctx, 'ожидался словарь', 'a dictionary was expected')
    found, value = _lookup(argument, key)
    if not found:
        return kit.fail(ctx, f'в словаре нет ключа {reasons.short_repr(key, 40)}',
                        f'the dictionary has no key {reasons.short_repr(key, 40)}')
    return (yield from kit.transform(value, inner, ctx, (f'значения ключа {key!r}', f'the value of key {key!r}')))


# --- list ---

def _is_list(value):
    return isinstance(value, (list, tuple))


_ITEMS = ('элементов списка', 'list items')


@leaf('list.size_in_range', (P('min', 'int'), P('max', 'int')), 'в списке от {min} до {max} элементов',
      'the list has from {min} to {max} items')
def list_size_in_range(argument, **bounds):
    if not _is_list(argument):
        return expect('list', argument)
    return in_range(len(argument), bounds['min'], bounds['max'])


def _list_quantifier(name, mode, ru, en, with_n=False):
    schema = ((P('n', 'int'),) if with_n else ()) + (P('inner', 'assertion'),)

    @composite(name, schema, ru, en)
    def body(argument, ctx, inner, n=0):
        if not _is_list(argument):
            return kit.fail(ctx, 'ожидался список', 'a list was expected')
        items = kit.over_values(argument, inner, 'элемент', 'item', ctx)
        return (yield from kit.quantify(items, inner, mode, n, ctx, _ITEMS))
    return body


list_each = _list_quantifier('list.each', kit.EACH, 'для каждого элемента списка верно: {inner}',
                             'for every list item: {inner}')
list_at_least_n = _list_quantifier('list.at_least_n', kit.AT_LEAST, 'хотя бы для {n} элементов списка верно: {inner}',
                                   'for at least {n} list items: {inner}', with_n=True)
list_none = _list_quantifier('list.none', kit.NONE, 'ни для одного элемента списка не верно: {inner}',
                             'for no list item: {inner}')


@composite('list.nth_asserts', (P('n', 'int'), P('from_end', 'bool', False), P('inner', 'assertion')),
           lambda p: f'для {p["n"]}-го элемента списка {"с конца" if p["from_end"] else "с начала"} верно: {p["inner"]}',
           lambda p: f'for list item #{p["n"]} {"from the end" if p["from_end"] else "from the start"}: {p["inner"]}')
def list_nth_asserts(argument, ctx, n, from_end, inner):
    if not _is_list(argument):
        return kit.fail(ctx, 'ожидался список', 'a list was expected')
    if not 1 <= n <= len(argument):
        return kit.fail(ctx, f'в списке {len(argument)} элементов, элемента №{n} нет',
                        f'the list has {len(argument)} items, no item #{n}')
    value = argument[-n] if from_end else argument[n - 1]
    return (yield from kit.transform(value, inner, ctx, (f'элемента №{n}', f'item #{n}')))


def _numbers(argument, ctx):
    """Список чисел или причина (для статистики)."""
    if not _is_list(argument):
        return None, kit.fail(ctx, 'ожидался список', 'a list was expected')
    for index, item in enumerate(argument, 1):
        if not is_num(item):
            return None, kit.fail(ctx, f'элемент №{index} не число: {reasons.short_repr(item, 40)}',
                                  f'item #{index} is not a number: {reasons.short_repr(item, 40)}')
    return argument, None


def _stat(name, ru_what, en_what, compute, sync=True):
    @composite(name, (P('inner', 'assertion'),), f'для {ru_what} элементов списка верно: {{inner}}',
               f'for the {en_what} of the list: {{inner}}', sync=sync)
    def body(argument, ctx, inner):
        values, failure = _numbers(argument, ctx)
        if values is None:
            return failure
        try:
            value = compute(values)
        except (statistics.StatisticsError, TypeError, ValueError, ArithmeticError) as error:
            return kit.fail(ctx, f'{ru_what} не вычисляется: {error}', f'the {en_what} cannot be computed: {error}')
        return (yield from kit.transform(value, inner, ctx, (ru_what, en_what)))
    return body


list_sum_asserts = _stat('list.sum_asserts', 'суммы', 'sum', lambda values: sum(values))
list_mean_asserts = _stat('list.mean_asserts', 'среднего арифметического', 'arithmetic mean', statistics.mean)
list_geometric_mean_asserts = _stat('list.geometric_mean_asserts', 'среднего геометрического', 'geometric mean',
                                    statistics.geometric_mean)
list_median_asserts = _stat('list.median_asserts', 'медианы', 'median', statistics.median)
list_variance_asserts = _stat('list.variance_asserts', 'дисперсии', 'variance', statistics.pvariance)


@composite('list.sorted_asserts', (P('order', 'choice', 'asc', ('asc', 'desc')), P('inner', 'assertion')),
           lambda p: f'для списка, отсортированного по {"возрастанию" if p["order"] == "asc" else "убыванию"}, верно: '
                     f'{p["inner"]}',
           lambda p: f'for the list sorted {"ascending" if p["order"] == "asc" else "descending"}: {p["inner"]}')
def list_sorted_asserts(argument, ctx, order, inner):
    if not _is_list(argument):
        return kit.fail(ctx, 'ожидался список', 'a list was expected')
    try:
        ordered = sorted(argument, reverse=order == 'desc')
    except TypeError as error:
        return kit.fail(ctx, f'элементы несравнимы: {error}', f'items are not comparable: {error}')
    return (yield from kit.transform(ordered, inner, ctx, ('отсортированного списка', 'the sorted list')))


@composite('list.filtered_asserts', (P('filter_inner', 'assertion'), P('inner', 'assertion')),
           'для списка из элементов, где верно «{filter_inner}», верно: {inner}',
           'for the list of items where «{filter_inner}» holds: {inner}')
def list_filtered_asserts(argument, ctx, filter_inner, inner):
    if not _is_list(argument):
        return kit.fail(ctx, 'ожидался список', 'a list was expected')
    kept = []
    for item in argument:
        if (yield filter_inner(item)) is True:
            kept.append(item)
    return (yield from kit.transform(kept, inner, ctx, ('отобранных элементов', 'the filtered items')))


@composite('list.concatenated_asserts', (P('inner', 'assertion'),), 'для склейки строк списка верно: {inner}',
           'for the concatenation of the list strings: {inner}')
def list_concatenated_asserts(argument, ctx, inner):
    if not _is_list(argument):
        return kit.fail(ctx, 'ожидался список', 'a list was expected')
    if not all(is_str(item) for item in argument):
        return kit.fail(ctx, 'склеиваются только строки: в списке есть не строка',
                        'only strings are concatenated: the list has a non-string')
    return (yield from kit.transform(kit.limited(''.join(argument), 'склейка строк'), inner, ctx,
                                     ('склейки строк', 'the concatenation')))


@composite('list.flattened_asserts', (P('inner', 'assertion'),), 'для склейки вложенных списков верно: {inner}',
           'for the concatenation of the nested lists: {inner}')
def list_flattened_asserts(argument, ctx, inner):
    if not _is_list(argument):
        return kit.fail(ctx, 'ожидался список', 'a list was expected')
    if not all(_is_list(item) for item in argument):
        return kit.fail(ctx, 'склеиваются только списки: в списке есть не список',
                        'only lists are concatenated: the list has a non-list')
    flat = [value for item in argument for value in item]
    return (yield from kit.transform(kit.limited(flat, 'склейка списков'), inner, ctx,
                                     ('склейки списков', 'the flattened list')))


SPECS = (dict_size_in_range, dict_each_key, dict_at_least_n_keys, dict_no_key, dict_each_value, dict_at_least_n_values,
         dict_no_value, dict_has_key, dict_value_asserts, list_size_in_range, list_each, list_at_least_n, list_none,
         list_nth_asserts, list_sum_asserts, list_mean_asserts, list_geometric_mean_asserts, list_median_asserts,
         list_variance_asserts, list_sorted_asserts, list_filtered_asserts, list_concatenated_asserts,
         list_flattened_asserts)
