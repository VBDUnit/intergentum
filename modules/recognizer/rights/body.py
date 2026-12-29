# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Полный разбор сообщения-права (ТЗ 2.3 §2.9, §3) — вне замка: строгий YAML ядра и деревья ограничений движка 042.

Для пустых необязательных вложений под замком читается также наличие ограничений в структуре права.
Ограничение аргумента — дерево строгим YAML под `constraint`; без `uses` дерево проверяет само значение аргумента, с
`uses` — словарь `{value, <заявленные имена>}`: другие аргументы вызова по имени, `imports` / `exports` (счётчики по
родословной), `global_vars` (решение архитектора 21.10, вопрос о доп-переменных, вариант (а)). Разобранное кешируется
по (id сообщения, поколение): сообщение неизменно, пока не сменилось поколение."""
import dataclasses

from kernel.rules.errors import AssertionTreeError, AssertionTreeLoadError
from modules.recognizer import state

#: Табу смертельной триады (концепт «Запрет смертельной триады»): в праве перечислены соблюдённые, остальные нарушены.
TABOOS = ('untrusted', 'confidential', 'external')
#: Имена доп-переменных, которые не являются аргументами вызова.
IMPORTS = 'imports'
EXPORTS = 'exports'
GLOBAL_VARS = 'global_vars'
VALUE = 'value'
SPECIAL_VARIABLES = frozenset((IMPORTS, EXPORTS, GLOBAL_VARS))


class RightParseError(ValueError):
    """Право не разобрано: текст вне строгого YAML, не та форма или дерево ограничения не загрузилось."""

    def __init__(self, text, *, issues=()):
        super().__init__(text)
        self.issues = issues


@dataclasses.dataclass(frozen=True)
class ArgumentRule:
    """Ограничение одного аргумента: дерево движка, заявленные доп-переменные, проза автора права, текст дерева как в
    праве (`None` — ограничения нет; Grant-API ролей отдаёт его «как есть»)."""
    tree: object
    uses: tuple
    description: str
    constraint: str | None = None


@dataclasses.dataclass(frozen=True)
class RightBody:
    """Тело права: проза тула, соблюдённые табу, ограничения по именам аргументов (casefold)."""
    description: str
    taboo_kept: frozenset
    arguments: dict
    rendered: dict = dataclasses.field(default_factory=dict)

    @property
    def lethal(self):
        """Нарушены все три табу сразу (соблюдённых из триады нет)."""
        return not (self.taboo_kept & set(TABOOS))


class NotParsed(LookupError):
    """Права нет в кеше, а разбирать нельзя (под замком: строгий YAML и деревья — неатомарные двери)."""


def parse(ctx, message_id, generation, text, *, cached_only=False, cache=None):
    """Разобранное право из кеша или разбором; ошибка разбора — `RightParseError` (тоже в кеш: текст тот же).
    `cached_only` — только из кеша, нет — `NotParsed`."""
    if cache is not None:
        if text not in cache:
            try:
                cache[text] = _parse(ctx, text)
            except RightParseError as error:
                cache[text] = error
        value = cache[text]
        if isinstance(value, RightParseError):
            raise value
        return value
    key = (message_id.value, generation)
    found, value = state.RIGHTS.try_get(key)
    if not found and cached_only:
        raise NotParsed(key)
    if not found:
        try:
            value = _parse(ctx, text)
        except RightParseError as error:
            value = error
        if state.RIGHTS.size() >= state.SETTINGS.rights.cache_size:
            state.RIGHTS.clear()                         # предел памяти: кеш — ускорение, не данные
        state.RIGHTS.set(key, value)
    if isinstance(value, RightParseError):
        raise value
    return value


def _parse(ctx, text):
    head, arguments = _argument_specs(ctx, text)
    rules = {}
    for name, spec in arguments.items():
        rules[str(name).casefold()] = _rule(ctx, name, spec)
    kept = head.get('taboo_kept', [])
    if not isinstance(kept, list):
        raise RightParseError('«taboo_kept» — не список (блочный: строка «- имя» на табу)')
    rendered = head.get('rendered')
    return RightBody(_text(head.get('description')), frozenset(str(item).casefold() for item in kept), rules,
                     rendered if isinstance(rendered, dict) else {})


def _argument_specs(ctx, text):
    try:
        documents = ctx.kernel_parse_strict_yaml_non_atomic(text)
    except ValueError as error:
        raise RightParseError(f'текст права вне строгого YAML: {error}') from None
    head = documents[0] if documents else None
    if not isinstance(head, dict):
        raise RightParseError('первый документ права — не отображение')
    arguments = head.get('arguments', {})
    if not isinstance(arguments, dict):
        raise RightParseError('«arguments» — не отображение имён аргументов')
    return head, arguments


def constrained_names(ctx, right, candidates):
    """Имена с ограничением. На холодном кеше читается только внешний YAML, деревья остаются текстом."""
    found, body = state.RIGHTS.try_get((right.message_id.value, right.generation))
    if found:
        if isinstance(body, RightParseError):
            return candidates  # штатная проверка объяснит ошибку права
        return {name for name in candidates if name in body.arguments and body.arguments[name].tree is not None}
    try:
        _, arguments = _argument_specs(ctx, right.text)
    except RightParseError:
        return candidates
    specs = {str(name).casefold(): spec for name, spec in arguments.items()}
    return {name for name in candidates if name in specs and
            (not isinstance(specs[name], dict) or specs[name].get('constraint') is not None)}


def _rule(ctx, name, spec):
    if not isinstance(spec, dict):
        raise RightParseError(f'аргумент «{name}»: описание — не отображение')
    uses = spec.get('uses', [])
    if not isinstance(uses, list) or not all(isinstance(item, str) and item for item in uses):
        raise RightParseError(f'аргумент «{name}»: «uses» — блочный список имён')
    constraint = spec.get('constraint')
    tree = None
    if constraint is not None:
        if not isinstance(constraint, str):
            raise RightParseError(f'аргумент «{name}»: «constraint» — дерево строгим YAML блок-литералом «|»')
        try:
            tree = ctx.kernel_parse_assertion_tree_non_atomic(constraint, 'yaml', name=f'{name}', strict=True)
        except AssertionTreeLoadError as error:
            raise RightParseError(f'аргумент «{name}»: дерево ограничения не загрузилось: {error}',
                                  issues=error.issues) from None
        except (AssertionTreeError, ValueError) as error:
            raise RightParseError(f'аргумент «{name}»: дерево ограничения не загрузилось: {error}') from None
    return ArgumentRule(tree, tuple(item.casefold() for item in uses), _text(spec.get('description')), constraint)


def _text(value):
    return value if isinstance(value, str) else ''
