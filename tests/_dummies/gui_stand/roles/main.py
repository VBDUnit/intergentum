# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Подставной модуль ролей стенда модуля gui: публичная функция `roles_build_rights(rights, strong=True)` (арх ролей,
v26.93/v26.95, async) — права в формате секции `tools:` файла роли → свободные сообщения-права (текст — строгий YAML
приложения распознавателя, мета `type=tool`, слабое — `extended_tool=true`); не список или право без `tool` —
`ValueError`. Тест читает `GRANTS` (что просили построить). Событие `grants_changed` (арх ролей §7, конвенция 060):
пара `subscribe_/unsubscribe_grants_changed_event_async` — функции атомарные, обработчик — корутина; тест выпускает
событие `fire_grants_changed(activity_id)`.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
GRANTS = []
_CTX = []
_HANDLERS = {}


def subscribe_grants_changed_event_async(handler):
    key = len(_HANDLERS) + 1
    _HANDLERS[key] = handler
    return key


def unsubscribe_grants_changed_event_async(key):
    return _HANDLERS.pop(key, None) is not None


async def fire_grants_changed(activity_id):
    for handler in list(_HANDLERS.values()):
        await handler(activity_id)


def _text(spec):
    lines = [f"tool: {spec['tool']}"]
    if spec.get('taboo_kept'):
        lines.append('taboo_kept:')
        lines += [f'  - {taboo}' for taboo in spec['taboo_kept']]
    if spec.get('arguments'):
        lines.append('arguments:')
        for name, rule in spec['arguments'].items():
            lines.append(f'  {name}:')
            constraint = rule.get('constraint')
            if constraint:
                lines.append('    constraint: |')
                lines += ['      ' + row for row in constraint.rstrip('\n').split('\n')]
    return '\n'.join(lines) + '\n'


async def roles_build_rights(rights, strong=True):
    from kernel.entities.chunks import TextChunk
    from kernel.entities.message import Message
    from kernel.entities.meta import AREA_GLOBAL
    if not isinstance(rights, list) or not rights:
        raise ValueError('права — непустой список')
    out = []
    for right in rights:
        if not isinstance(right, dict) or not right.get('tool'):
            raise ValueError('у права нет tool')
        message = Message((TextChunk(_text(right)),))
        message.meta.set(AREA_GLOBAL, 'type', 'tool')
        if not strong:
            message.meta.set(AREA_GLOBAL, 'extended_tool', True)
        out.append(message)
        GRANTS.append((right['tool'], strong))
    return out


def init(ctx):
    from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC
    GRANTS.clear()
    _HANDLERS.clear()
    _CTX[:] = [ctx]
    ctx.kernel_register_public_function_atomic('roles_build_rights', roles_build_rights, 'права → сообщения',
                                               FUNCTION_ASYNC)
    ctx.kernel_register_public_function_atomic('subscribe_grants_changed_event_async',
                                               subscribe_grants_changed_event_async, 'подписка', FUNCTION_ATOMIC)
    ctx.kernel_register_public_function_atomic('unsubscribe_grants_changed_event_async',
                                               unsubscribe_grants_changed_event_async, 'отписка', FUNCTION_ATOMIC)
    return None


def unload(ctx):
    ctx.kernel_unregister_public_function_atomic('unsubscribe_grants_changed_event_async')
    ctx.kernel_unregister_public_function_atomic('subscribe_grants_changed_event_async')
    ctx.kernel_unregister_public_function_atomic('roles_build_rights')
    _CTX.clear()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    return None
