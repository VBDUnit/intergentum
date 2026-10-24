# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Подставной модуль ролей стенда модуля gui: публичная функция `roles_set_tool_grant(activity_id, tool_name,
grant_spec, mode, extended=False)` (арх ролей §8, v26.84) — пишет сообщение-право в ленту активности: текст — строгий
YAML приложения распознавателя из структуры права, мета `type=tool`, слабое — `extended_tool=true`. Автор — эмиттер
активности (автор права — не получательница). Тест читает `GRANTS`. Событие `grants_changed` (арх ролей §7, конвенция
060): пара `subscribe_/unsubscribe_grants_changed_event_async` — регистрация синхронная, обработчик — корутина; тест
выпускает событие `fire_grants_changed(activity_id)`.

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


def roles_set_tool_grant(activity_id, tool_name, grant_spec, mode, extended=False):
    from kernel.entities.chunks import TextChunk
    from kernel.entities.message import Message
    from kernel.entities.meta import AREA_GLOBAL
    ctx = _CTX[0]
    author = ctx.kernel_get_activity_info_atomic(activity_id).emitter_id
    message = Message((TextChunk(_text(grant_spec)),), author=author)
    message.meta.set(AREA_GLOBAL, 'type', 'tool')
    if extended:
        message.meta.set(AREA_GLOBAL, 'extended_tool', True)
    ctx.kernel_add_message_atomic(activity_id, message)
    GRANTS.append((activity_id, tool_name, mode, extended))
    return None


def init(ctx):
    from kernel.modules import FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
    GRANTS.clear()
    _HANDLERS.clear()
    _CTX[:] = [ctx]
    ctx.kernel_register_public_function_atomic('roles_set_tool_grant', roles_set_tool_grant, 'запись права',
                                               FUNCTION_NON_ATOMIC)
    ctx.kernel_register_public_function_atomic('subscribe_grants_changed_event_async',
                                               subscribe_grants_changed_event_async, 'подписка', FUNCTION_ATOMIC)
    ctx.kernel_register_public_function_atomic('unsubscribe_grants_changed_event_async',
                                               unsubscribe_grants_changed_event_async, 'отписка', FUNCTION_ATOMIC)
    return None


def unload(ctx):
    ctx.kernel_unregister_public_function_atomic('unsubscribe_grants_changed_event_async')
    ctx.kernel_unregister_public_function_atomic('subscribe_grants_changed_event_async')
    ctx.kernel_unregister_public_function_atomic('roles_set_tool_grant')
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
