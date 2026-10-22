# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Описания тулов для права (ТЗ 2.5 §2.6 п.4; арх 060 «Функция-резолвер подстановок в описаниях тулов»).

Текст описания — у тула на языке настройки; ключи `{{…}}` в нём (и внутри условий `{{#iif}}`) находятся разбором
шаблона ядром, значения отдаёт владелец тула своей публичной функцией `get_tool_description_variable_value` пачкой —
по обязательной процедуре 060 (загружен? функция есть? класс «неатомарная синхронная»?), с деревьями ограничений этого
права; затем один рендер режимом «только данные». Функции нет — нейтральная заглушка на месте ключей и INFO
`roles.description_resolver_missing` (раз на владельца за сборку)."""
import types

from kernel.modules import FUNCTION_NON_ATOMIC
from kernel.notifications import SEVERITY_INFO
from kernel.render import TEMPLATE_ONLY

RESOLVER = 'get_tool_description_variable_value'
RESOLVER_MISSING = 'roles.description_resolver_missing'
#: Нейтральная заглушка на месте ключа без значения — без внутренней кухни (арх 060).
STUB = '(not available)'
_DATA = 'data'
_CONTAINERS = ('body', 'otherwise')


def data_names(template):
    """Имена данных верхнего уровня шаблона (`{{ключ}}`, `{{#if ключ}}`, `{{#each ключ}}`, `{{#iif ключ …}}`), в
    порядке появления; имена внутри тела `{{#each}}` — относительно элемента и наружу не идут."""
    found = []

    def walk(nodes, top):
        for node in nodes:
            path = getattr(node, 'path', None)
            if top and path is not None and path.kind == _DATA and path.up == 0 and path.text not in found:
                found.append(path.text)
            inner = top and type(node).__name__ != 'Each'
            for field in _CONTAINERS:
                walk(getattr(node, field, ()), inner)
            for branch in getattr(node, 'branches', ()):
                walk(branch, top)
            for _weight, option in getattr(node, 'options', ()):
                walk(option, top)

    walk(template.nodes, True)
    return tuple(found)


def _nested(values):
    """Плоские ключи `a.b` → вложенные словари: рендер идёт по сегментам пути."""
    data = {}
    for key, value in values.items():
        segments = key.split('.')
        level = data
        for segment in segments[:-1]:
            level = level.setdefault(segment, {})
        level[segments[-1]] = value
    return data


def _ask_owner(ctx, owner, keys, tool_name, argument_name, constraints):
    """Значения у владельца тула по процедуре 060 → словарь; функции нет — `None`."""
    if not ctx.kernel_module_exists_atomic(owner):
        return None
    functions = {item.name: item for item in ctx.kernel_get_module_public_functions_atomic(owner)}
    function = functions.get(RESOLVER)
    if function is None or function.function_class != FUNCTION_NON_ATOMIC:
        return None
    values = ctx.kernel_call_module_function_non_atomic(owner, RESOLVER, keys, tool_name, argument_name, constraints)
    return dict(values) if isinstance(values, dict) else {}


async def render_async(ctx, info, text, argument_name, trees, missing_owners):
    """Готовый текст описания тула (`argument_name=None`) или его аргумента."""
    template = ctx.kernel_parse_text_template_non_atomic(text, TEMPLATE_ONLY)
    keys = data_names(template)
    if not keys:
        return text
    values = _ask_owner(ctx, info.owner, keys, info.name, argument_name, types.MappingProxyType(dict(trees)))
    if values is None:
        values = {}
        if info.owner not in missing_owners:
            missing_owners.add(info.owner)
            ctx.kernel_notify_atomic(SEVERITY_INFO, RESOLVER_MISSING,
                                     {'text': f'у модуля {info.owner} нет функции {RESOLVER}, а в описании тула '
                                              f'{info.name} есть ключи {", ".join(keys)}: на их месте заглушка',
                                      'owner': info.owner, 'tool': info.name})
    data = _nested({key: values.get(key, STUB) for key in keys})
    return await ctx.kernel_render_text_async(template, data, TEMPLATE_ONLY)
