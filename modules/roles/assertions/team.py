# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Expose live team membership to ordinary dictionary and number constraints."""
from kernel.activities.errors import ActivityNotFoundError
from kernel.entities.activity import AGENT, AgentActivity
from kernel.entities.identifiers import AgentActivityId
from kernel.rules import AssertionContextError, AssertionParameter, kit
from modules.roles import install, state


def _team(caller, leader, ctx):
    managers = []
    for card in caller.lineage:
        if card.room_id != caller.room_id or card.kind != AGENT:
            continue
        ancestor = ctx.find_ancestor(card)
        if ancestor is None:
            # The role of a dead manager is unavailable. Do not silently start a new team.
            return None
        role = install.identify(state.CTX, ancestor.id)
        if role and role[0].casefold() == leader.casefold():
            managers.append(ancestor.id)
    root = managers[0] if managers else caller.id
    descendants = state.CTX.kernel_get_descendants_atomic(root)
    return {'leaders_above': [manager.value for manager in managers],
            'members': [root.value] + [item.value for item in descendants if isinstance(item, AgentActivityId)]}


def team_state_asserts(argument, leader, inner, ctx):
    if ctx.caller is None:
        raise AssertionContextError('team membership requires a caller')
    caller = ctx.find_activity(ctx.caller)
    if not isinstance(caller, AgentActivity):
        return kit.fail(ctx, 'вызывающий агент недоступен', 'the calling agent is unavailable')
    try:
        team = _team(caller, leader, ctx)
    except ActivityNotFoundError:
        team = None
    if team is None:
        return kit.fail(ctx, 'состав команды больше нельзя подтвердить', 'team membership can no longer be verified')
    team['value'] = argument
    return (yield from kit.transform(team, inner, ctx, ('состава команды', 'team membership')))


ASSERTIONS = (
    ('roles.team_state_asserts', team_state_asserts,
     (AssertionParameter('leader', 'str'), AssertionParameter('inner', 'assertion')),
     'Проверяет value, список агентов команды members и список предков leaders_above с ролью leader.',
     {'ru': lambda p: f'для команды под руководством {p["leader"]}: {p["inner"]}',
      'en': lambda p: f'for the team led by {p["leader"]}: {p["inner"]}'}),
)
