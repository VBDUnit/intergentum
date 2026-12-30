# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Готовая проза из регистрации, условий права и данных владельца тула. Текст данных повторно не разбирается."""
import dataclasses
from types import MappingProxyType

from kernel.modules import FUNCTION_NON_ATOMIC
from kernel.notifications import SEVERITY_INFO
from kernel.render import TEMPLATE_ONLY, TextRenderError
from kernel.rules import AssertionCheckError, AssertionUnavailableError, CheckContext
from kernel.tools.help import MAX_OUTPUT, meaningful

RESOLVER = 'get_tool_description_variable_value'
STUB = '(not available)'
RESOLVER_MISSING = 'roles.description_resolver_missing'


class _Candidate(dict):
    """Корень ограничения с uses до вызова. Известно только проверяемое значение.

    Отсутствие других данных не означает, что аргумент точно не будет передан.
    Отказ от ответа в самом обращении к ключу оставляет выбор ветки движку 042.
    """

    def __missing__(self, key):
        raise AssertionUnavailableError(f'пока неизвестно значение {key!r}')

    def __contains__(self, key):
        if not super().__contains__(key):
            self.__missing__(key)
        return True

    def get(self, key, default=None):
        return self[key]

    def _incomplete(self, *args):
        raise AssertionUnavailableError('полный состав аргументов ещё неизвестен')

    __len__ = __iter__ = keys = items = values = __eq__ = __ne__ = _incomplete


@dataclasses.dataclass(frozen=True, slots=True)
class _Suggestions:
    """Условия одного аргумента для владельца тула. Решение о запуске остаётся у распознавателя."""

    rules: tuple
    context: CheckContext

    def check(self, value):
        if not self.rules:
            return False
        unknown = False
        for tree, uses in self.rules:
            try:
                if tree.check(_Candidate(value=value) if uses else value, self.context) is not True:
                    return False
            except AssertionCheckError:
                unknown = True
        return None if unknown else True

    def prose(self, language=None):
        return '\n'.join(tree.prose(language) for tree, _ in self.rules)


def _for_owner(info, constraints, caller):
    if constraints is None:
        return None  # общий справочник автора прав
    context = CheckContext(prospective=True, reason_depth=0, caller=caller)
    secret_names = {a.name for a in info.arguments if a.secret}
    result = {}
    for arg in info.arguments:
        rules = constraints.get(arg.name, ())
        if arg.secret or any(not secret_names.isdisjoint(uses) for _, uses in rules):
            rules = ()
        result[arg.name] = _Suggestions(tuple(rules), context)
    return MappingProxyType(result)


def _values(ctx, info, keys, argument, constraints, caller, missing):
    if ctx.kernel_module_exists_atomic(info.owner):
        functions = ctx.kernel_get_module_public_functions_atomic(info.owner)
        if any(f.name == RESOLVER and f.function_class == FUNCTION_NON_ATOMIC for f in functions):
            values = ctx.kernel_call_module_function_non_atomic(
                info.owner, RESOLVER, keys, info.name, argument, _for_owner(info, constraints, caller))
            return values if isinstance(values, dict) else {}
    if missing is None or info.owner not in missing:
        if missing is not None:
            missing.add(info.owner)
        ctx.kernel_notify_atomic(SEVERITY_INFO, RESOLVER_MISSING,
                                 {'text': f'у модуля {info.owner} нет функции подстановки для тула {info.name}',
                                  'owner': info.owner, 'tool': info.name})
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


def render(ctx, info, language, *, node=None, argument=None, lod=1.0, constraints=None, counts=None,
           missing_owners=None, caller=None):
    """Общая сборка для выдачи права, справочника и запроса описания у распознавателя."""
    body = info.description_body(language, node=node, argument=argument)
    text = body.text
    if counts is not None:
        counts.extend(body.counts)
    if body.template is not None:
        options = dataclasses.replace(TEMPLATE_ONLY, lod=lod, language=language, missing_policy='empty')
        keys = body.data_names(lod)
        values = _values(ctx, info, keys, argument, constraints, caller, missing_owners) if keys else {}
        text = ctx.kernel_try_render_text_non_atomic(body.template, _data(keys, values), options)
    if text is None:
        raise TextRenderError(f'{info.name}: не удалось вычислить условие описания синхронно')
    if argument is None and (node is None or node is info.help.root) and not meaningful(text):
        raise TextRenderError(f'{info.name}: пустой корень справки')
    if len(text) > MAX_OUTPUT:
        raise TextRenderError(f'{info.name}: превышен размер главы, автору нужно разделить текст')
    return text
