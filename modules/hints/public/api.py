# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции модуля подсказок (арх §8) — класс «неатомарная синхронная»: рендер вариантов вне замка + одна
атомарная операция ядра. Кэпа здесь нет — функции для оператора и модулей; кэп само-напоминаний — в теле тула.

Расхождение с каноном (в отчёт): `hints_update_declaration` / `hints_remove_declaration` принимают и id активности —
у ядра нет двери «найти сообщение по id без ленты» (`kernel_get_message_atomic(activity_id, message_id)`).

`every` — текстом, как у тулов: «N messages» (N ответов агента), «N minutes», «N ktokens»; `scope` — `me`,
`me_and_subagents`, `everything_inside`; `times` — целое ≥ 1 или `None` (без конца)."""
from kernel.activities import KEEP_META
from kernel.entities.identifiers import Identifier
from modules.hints import declarations as decl
from modules.hints import prose, state


class DeclarationError(ValueError):
    """Декларация не собирается: неверная частота, область, число раз или пустой текст."""


def build(text, every, scope, times):
    """Аргументы → `prose.Declaration`; неверное — `DeclarationError` с причиной по-английски."""
    if not isinstance(text, str) or not text.strip():
        raise DeclarationError('the reminder text is empty')
    parsed_every = prose.parse_every(every)
    if parsed_every is None:
        raise DeclarationError(f'every is "N messages", "N minutes" or "N ktokens", got {every!r}')
    if scope not in prose.SCOPES:
        raise DeclarationError(f'scope is one of {", ".join(prose.SCOPES)}, got {scope!r}')
    if times is not None and (isinstance(times, bool) or not isinstance(times, int) or times < 1):
        raise DeclarationError(f'times is a whole number above zero, got {times!r}')
    return prose.Declaration(scope, parsed_every[0], parsed_every[1], times, text.strip())


def _id(value):
    return value if isinstance(value, Identifier) else Identifier.parse(str(value))


def hints_add_declaration(activity_id, text, every, scope='me', times=None, by=None):
    """Положить декларацию в ленту активности → id сообщения. `by` — id постановщика (тулы `_for` и сам агент)."""
    ctx = state.CTX
    declaration = build(text, every, scope, times)
    activity = ctx.kernel_get_activity_atomic(_id(activity_id))
    variants = decl.render_variants(ctx, declaration.text)
    message = decl.declaration_message(prose.render(declaration), _id(by) if by is not None else None)
    with decl.service_scope(activity):
        message_id = ctx.kernel_add_message_atomic(activity.id, message)
    decl.remember(message_id.value, declaration.text, variants)
    return message_id


def _declaration(ctx, activity_id, message_id):
    message = ctx.kernel_get_message_atomic(activity_id, message_id)
    if decl.meta_value(message, decl.DECLARATION_KEY) is not True:
        raise DeclarationError(f'{message_id.value} is not a reminder declaration')
    return message


def hints_update_declaration(activity_id, message_id, text=None, every=None, scope=None, times=None):
    """Заменить содержимое декларации (тот же id, мета сохраняется); не заданное — как было."""
    ctx = state.CTX
    activity_id, message_id = _id(activity_id), _id(message_id)
    message = _declaration(ctx, activity_id, message_id)
    old = prose.parse(decl.text_of(message))
    if old is None:
        raise DeclarationError(f'declaration {message_id.value} is damaged and cannot be changed, only removed')
    every_text = every if every is not None else f'{old.every} {old.every_kind}'
    declaration = build(text if text is not None else old.text, every_text, scope or old.scope,
                        times if times is not None else old.times)
    variants = decl.render_variants(ctx, declaration.text)
    source = decl.declaration_message(prose.render(declaration))
    activity = ctx.kernel_get_activity_atomic(activity_id)
    with decl.service_scope(activity):
        ctx.kernel_replace_message_content_atomic(activity_id, message_id, source, KEEP_META)
    decl.forget(message_id.value)
    decl.remember(message_id.value, declaration.text, variants)
    return None


def hints_remove_declaration(activity_id, message_id):
    ctx = state.CTX
    activity_id, message_id = _id(activity_id), _id(message_id)
    _declaration(ctx, activity_id, message_id)
    ctx.kernel_remove_message_atomic(activity_id, message_id)
    decl.forget(message_id.value)
    return None


def hints_list_declarations(activity_id):
    """Декларации, действующие на активность по родословной: кортеж словарей (id, лента, своя ли, кем поставлена,
    область, частота, раз, текст)."""
    ctx = state.CTX
    activity_id = _id(activity_id)
    out = []
    for item in decl.collect(ctx, activity_id):
        out.append({'id': item.message.id.value, 'feed': item.activity_id.value, 'own': item.own,
                    'by': decl.meta_value(item.message, decl.BY_KEY), 'scope': item.parsed.scope,
                    'every': f'{item.parsed.every} {item.parsed.every_kind}', 'times': item.parsed.times,
                    'text': item.parsed.text})
    return tuple(out)


FUNCTIONS = (
    ('hints_add_declaration', hints_add_declaration, 'положить декларацию напоминания в ленту → id сообщения'),
    ('hints_update_declaration', hints_update_declaration, 'изменить декларацию (тот же id)'),
    ('hints_remove_declaration', hints_remove_declaration, 'снять декларацию'),
    ('hints_list_declarations', hints_list_declarations, 'декларации, действующие на активность по родословной'),
)
