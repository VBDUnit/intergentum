# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждение туннеля Grant-API `roles.activity_id_is(ids)` (арх модуля §11, канон v26.116): «вызывающий — одна из
активностей `ids`». Вызывающего кладёт в контекст проверки проверяющий (`CheckContext.caller`, арх 042 §5) —
распознаватель кладёт агента, написавшего вызов; проверяемое значение аргумента утверждению безразлично. Нет
вызывающего в контексте — ошибка проверки, не ложь: молчаливое «нельзя» спрятало бы ошибку проверяющего.

Утверждение модуля, а не ядра: им расширение ограничений (`extend.py`) пускает в право предка конкретного потомка —
ветка «(наше И вызывающий — потомок)» для самого предка вечно ложна. Синхронное: сравнение строк."""
from kernel.rules import AssertionContextError, AssertionParameter

NAME = 'roles.activity_id_is'
SCHEMA = (AssertionParameter('ids', 'value_list'),)


def activity_id_is(argument, ids, ctx):
    caller = ctx.caller
    if caller is None:
        raise AssertionContextError(f'{NAME}: в контексте проверки нет вызывающей активности — проверяющий её не '
                                    f'положил (арх 042 §5)')
    if caller.value in {str(item) for item in ids}:
        return True
    return ctx.text(f'вызывающий «{caller.value}» — не из активностей {", ".join(map(str, ids))}',
                    f'the caller «{caller.value}» is not one of the activities {", ".join(map(str, ids))}')


def _prose(language):
    def prose(params):
        ids = ', '.join(str(item) for item in params.get('ids', ()))
        if language == 'ru':
            return f'вызывает одна из активностей: {ids}'
        return f'the caller is one of the activities: {ids}'
    return prose


ASSERTIONS = (
    (NAME, activity_id_is, SCHEMA,
     'Вызывающая активность (из контекста проверки) — одна из ids; туннели Grant-API ролей.',
     {'ru': _prose('ru'), 'en': _prose('en')}),
)
