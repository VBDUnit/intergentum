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
    'blocked': 'All rights of the agent {target} are {blocked|now blocked}: it cannot call any tool.',
    'blocked_same': 'All rights of the agent {target} are already blocked: nothing {changed|to change}.',
    'unblocked': 'The block of the rights of the agent {target} is {taken off|removed}.',
    'unblocked_same': 'The rights of the agent {target} are not blocked: nothing {to remove|removed}.',
    'own_role': 'Your role: {role} (file {path}).',
    'own_none': 'You have no role set by the roles module.',
    'agent_role': 'The role of the agent {target}: {role} (file {path}).',
    'agent_none': 'The agent {target} has no role set by the roles module.',
    'roles_none': 'There are no roles available.',
    'found_none': 'No agent of your room has the role {role}.',
    'refused_role': 'The role was not set: {reason}',
    'refused_params': 'The params argument is not valid: {reason}. Give a YAML mapping, one «name: value» per line.',
    'refused_additional': 'The additional_roles argument is not valid: {reason}. Give one role name, or a YAML list '
                          'of role names, one «- name» per line.',
    'refused_target': 'The target activity id {target} is not valid: {reason}',
    'refused_gone': 'There is no live activity {target}.',
    'refused_not_agent': 'The activity {target} is not an agent: roles are set only on agents.',
    'refused_outside': 'The agent {target} is outside your room: use the _interroom tool.',
    'refused_not_anywhere': 'The agent {target} is not found in any world of the tree.',
    'refused_silent': 'The agent {target} was not found here, and these worlds did not reply in {seconds} s: {silent}.',
    'refused_request': 'The other worlds could not be asked: {error}',
    'refused_max': 'max_results is a positive integer, got {value}.',
    'created': 'Agent {agent} is {created|started} with the role {role}.',
    'created_no_task': 'Agent {agent} is {created|started} with the role {role}; it has no task yet and waits for a message.',
    'created_before': 'Agent {agent} with the role {role} was already created by this call.',
    'start': '{Begin|Start} working on your task.',
    'aim_not_applied': 'The model aim was not applied: {reason}',
    'aim_no_inference': 'there is no inference module to apply it',
    'refused_generation_params': 'The generation_params argument is not valid: {reason}. Give one «key=value» per line.',
    'refused_extra_rights': 'The extra_rights argument is not valid: {reason}',
    'extra_useless': 'Granting {tools} is useless: these tools accept only a direct strong right, a weak one does not work.',
    'extra_unknown': 'There are no tools {tools}: these grants give nothing.',
}


async def say(ctx, key, **values):
    """Ответ тула по ключу банка: вариант — рендером ядра, параметры — простой заменой."""
    text = await ctx.kernel_render_text_async(BANK[key], None, VARIANTS_ONLY)
    for name, value in values.items():
        text = text.replace('{' + name + '}', str(value))
    return text
