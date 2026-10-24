# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Фикстура стенда бутстрапа: поддельный модуль ролей под именем `roles` — только публичная функция `roles_build(role,
params)` (асинхронная, как у настоящего): набор роли из двух свободных сообщений — право и проза с задачей из
`params`; роль `missing` — отказ `ValueError`, как отказ сборки у настоящего."""
from kernel.modules import FUNCTION_ASYNC

#: Строка прозы роли — по ней стенд узнаёт набор в выводе корневой.
PROSE = 'ROLE {role} FOR {task}'
RIGHT = 'tool: boot_answer\narguments:\n  text:\n    constraint: |\n      assert: const.true\n'


async def roles_build(role, params=None):
    from kernel.entities.chunks import TextChunk
    from kernel.entities.message import Message
    if role == 'missing':
        raise ValueError(f'роли «{role}» нет')
    right = Message((TextChunk(RIGHT),))
    right.meta.set('global', 'type', 'tool')
    task = (params or {}).get('task', '')
    return right, Message((TextChunk(PROSE.format(role=role, task=task)),))


def init(ctx):
    ctx.kernel_register_public_function_atomic('roles_build', roles_build, 'Набор роли поддельного модуля ролей.',
                                               FUNCTION_ASYNC)
    return None


def unload(ctx):
    ctx.kernel_unregister_public_function_atomic('roles_build')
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
