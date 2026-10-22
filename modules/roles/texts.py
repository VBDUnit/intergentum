# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тексты ответов тулов ролей (ТЗ 2.5 §2.9): по-английски — их читает модель; вариативно — `{a|b}` рендерит ядро
режимом «только варианты» (`VARIANTS_ONLY`), параметры `{имя}` подставляются простой заменой (без «|» рендер их не
трогает). Тела тулов асинхронные и вне замка — готовить строки заранее очередью, как в синхронном обработчике
распознавателя, не нужно."""
from kernel.render import VARIANTS_ONLY

BANK = {
    'set': '{Role|The role} {role} is {set|now set} for you.',
    'set_same': 'You already have the role {role} with these parameters: nothing {changed|to change}.',
    'assigned': '{Role|The role} {role} is {set|now set} for the agent {target}.',
    'assigned_same': 'The agent {target} already has the role {role} with these parameters: nothing {changed|to change}.',
    'removed': 'Your role {role} is {removed|taken off}.',
    'removed_none': 'You have no role set by the roles module: nothing {to remove|removed}.',
    'revoked': 'The role {role} of the agent {target} is {removed|taken off}.',
    'revoked_none': 'The agent {target} has no role set by the roles module: nothing {to remove|removed}.',
    'own_role': 'Your role: {role} (file {path}).',
    'own_none': 'You have no role set by the roles module.',
    'agent_role': 'The role of the agent {target}: {role} (file {path}).',
    'agent_none': 'The agent {target} has no role set by the roles module.',
    'roles_none': 'There are no roles available.',
    'found_none': 'No agent of your room has the role {role}.',
    'refused_role': 'The role was not set: {reason}',
    'refused_params': 'The params argument is not valid: {reason}. Give a YAML mapping, one «name: value» per line.',
    'refused_target': 'The target activity id {target} is not valid: {reason}',
    'refused_gone': 'There is no live activity {target}.',
    'refused_not_agent': 'The activity {target} is not an agent: roles are set only on agents.',
    'refused_outside': 'The agent {target} is outside your room: use the _interroom tool.',
    'refused_not_anywhere': 'The agent {target} is not found in any world of the tree.',
    'refused_silent': 'The agent {target} was not found here, and these worlds did not reply in {seconds} s: {silent}.',
    'refused_request': 'The other worlds could not be asked: {error}',
    'refused_max': 'max_results is a positive integer, got {value}.',
}


async def say(ctx, key, **values):
    """Ответ тула по ключу банка: вариант — рендером ядра, параметры — простой заменой."""
    text = await ctx.kernel_render_text_async(BANK[key], None, VARIANTS_ONLY)
    for name, value in values.items():
        text = text.replace('{' + name + '}', str(value))
    return text
