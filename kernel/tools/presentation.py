# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Формирование одного узла или аргумента 044 вне замка. Текст данных повторно не разбирается."""
import dataclasses
from types import MappingProxyType

from kernel.atomic import GATE_RENDER, assert_allowed_here
from kernel.language import pick_text
from kernel.modules.model import FUNCTION_NON_ATOMIC
from kernel.notifications import SEVERITY_INFO
from kernel.render import TEMPLATE_ONLY, TextRenderError, parser
from kernel.tools.help import MAX_OUTPUT, meaningful

RESOLVER = 'get_tool_description_variable_value'
STUB = '(not available)'


def _for_owner(kernel, constraints):
    """Фильтр подсказок по одному значению. Не даём резолверу запустить проверку с побочным действием."""
    result = {}
    unavailable = None
    for name, tree in (constraints or {}).items():
        if tree is None or not tree.preview_safe:
            if unavailable is None:
                unavailable = kernel.rules.kernel_parse_assertion_tree_non_atomic({'assert': 'const.false'}, 'structure')
            tree = unavailable
        result[name] = tree
    return MappingProxyType(result)


def _values(kernel, info, keys, argument, constraints, missing):
    modules = kernel.modules
    if modules.kernel_module_exists_atomic(info.owner):
        functions = modules.kernel_get_module_public_functions_atomic(info.owner)
        if any(f.name == RESOLVER and f.function_class == FUNCTION_NON_ATOMIC for f in functions):
            values = modules.kernel_call_module_function_non_atomic(
                info.owner, RESOLVER, keys, info.name, argument, _for_owner(kernel, constraints))
            return values if isinstance(values, dict) else {}
    if missing is not None:
        missing.add(info.owner)
    else:
        kernel.notifications.kernel_notify_atomic(SEVERITY_INFO, 'tools.description_resolver_missing',
                                                   f'{info.name}: у {info.owner} нет функции {RESOLVER}')
    return {}


def _data(keys, values):
    data = {}
    # От длинного пути к префиксу: ни разу не входим в словарь, возвращённый владельцем.
    for key in sorted(keys, key=lambda item: -item.count('.')):
        parts = key.split('.')
        level = data
        for part in parts[:-1]:
            level = level.setdefault(part, {})
        if parts[-1] in level:
            raise TextRenderError('конфликт путей подстановки в описании тула')
        level[parts[-1]] = values.get(key, STUB)
    return data


def render(kernel, info, language, *, node=None, argument=None, lod=1.0, constraints=None, counts=None,
           missing_owners=None):
    assert_allowed_here(GATE_RENDER)
    help_text = info.help
    if node is None:
        node = help_text.root
    elif node is not help_text.root and help_text.trace(node.address)[0][-1] is not node:
        raise TextRenderError(f'{info.name}: узел другой регистрации')
    language = language or kernel.language
    if argument is None:
        body = node.body(language, kernel.language)
    else:
        body = pick_text(help_text.fields[argument], language, kernel.language)
    text = body.text
    if counts is not None:
        counts.extend(body.counts)
    if body.template is not None:
        options = dataclasses.replace(TEMPLATE_ONLY, lod=lod, language=language, missing_policy='empty')
        keys = parser.data_names(body.template, level=lod)
        values = _values(kernel, info, keys, argument, constraints, missing_owners) if keys else {}
        text = kernel.kernel_try_render_text_non_atomic(body.template, _data(keys, values), options)
    if text is None or (argument is None and node is help_text.root and not meaningful(text)):
        raise TextRenderError(f'{info.name}: пустой корень справки')
    if len(text) > MAX_OUTPUT:
        raise TextRenderError(f'{info.name}: превышен размер главы, автору нужно разделить текст')
    return text
