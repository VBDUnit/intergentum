# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждения родства (письмо сессии ролей 06.11, решение владельца): прямой вопрос «агент ли адресат мне родитель»,
«тул ли» — вместо счёта поколений: в родословной лежат и тулы, через которые агент родился (`консьерж → create_agent →
агент`), так что «ближайший предок» по поколениям — тул, а не создатель.

Аргумент — id адресата (идентификатор либо видимая форма строкой); «вызывающий» — активность, чей вызов проверяется
(`CheckContext.caller`). Всё — только внутри комнаты (за её пределами ничего не существует; через границу ходят тулы
`_interroom`): родство ищется в карточках родословной с той же комнатой.

«Ближайший» — живой, и считается ТОЙ ЖЕ функцией, что тул `get_alive_parent_id` (`common.nearest_ancestor`): иначе тул
дал бы агенту один id, а право пропустило бы другой — тупик, в котором малая модель зацикливается. Поэтому их
регистрирует этот модуль, а не ядро. Синхронные: родословная — в памяти, поиск — атомарными чтениями."""
from kernel.entities.activity import AGENT, ROOM, TOOL
from kernel.rules import AssertionContextError, kit
from modules.basic_tools.common import is_agent, nearest_ancestor, parse_id

IS_CALLER = 'activity.is_caller'
PARENT_AGENT = 'activity.is_parent_agent_of_caller'
PARENT_TOOL = 'activity.is_parent_tool_of_caller'
NEAREST_PARENT_AGENT = 'activity.is_nearest_parent_agent_of_caller'
NEAREST_PARENT_TOOL = 'activity.is_nearest_parent_tool_of_caller'
CHILD_AGENT = 'activity.is_child_agent_of_caller'
NEAREST_CHILD_AGENT = 'activity.is_nearest_child_agent_of_caller'
#: Виды карточек «тул»: тулы и комнаты (как флаг `tools` у `get_alive_parent_id`).
TOOL_KINDS = (TOOL, ROOM)


def _caller(ctx):
    caller = getattr(ctx, 'caller', None)
    if caller is None:
        raise AssertionContextError('утверждению о родстве нужен вызывающий, а в контексте проверки его нет — '
                                    'проверяющий обязан положить CheckContext(caller=…)')
    return caller


def _target(argument, ctx):
    """Id адресата либо причина провала."""
    target, refusal = parse_id(argument)
    if refusal is not None:
        return None, kit.fail(ctx, 'аргумент — не id активности', 'the argument is not an activity id')
    return target, None


def is_caller(argument, ctx=None):
    caller = _caller(ctx)
    target, why = _target(argument, ctx)
    if why is not None:
        return why
    return True if target == caller else kit.fail(ctx, 'это другая активность', 'this is a different activity')


def _alive(activity_id, ctx):
    activity = ctx.find_activity(activity_id)
    if activity is None:
        return None, kit.fail(ctx, f'активности {activity_id.value} нет в этом мире',
                              f'activity {activity_id.value} is not in this world')
    return activity, None


def _in_lineage(activity, candidate_id, kinds):
    """`candidate_id` — в родословной `activity` в её комнате, карточкой одного из видов `kinds`."""
    return any(card.activity_id == candidate_id and card.room_id == activity.room_id and card.kind in kinds
               for card in activity.lineage)


def _parent(argument, ctx, kinds, ru, en):
    target, why = _target(argument, ctx)
    if why is not None:
        return why
    me, why = _alive(_caller(ctx), ctx)
    if why is not None:
        return why
    return True if _in_lineage(me, target, kinds) else kit.fail(ctx, ru, en)


def _nearest_parent(argument, ctx, agents, ru, en):
    target, why = _target(argument, ctx)
    if why is not None:
        return why
    me, why = _alive(_caller(ctx), ctx)
    if why is not None:
        return why
    nearest = nearest_ancestor(me.lineage, agents=agents, tools=not agents, room_id=me.room_id,
                               lookup=ctx.find_ancestor)
    return True if nearest is not None and nearest.id == target else kit.fail(ctx, ru, en)


def is_parent_agent_of_caller(argument, ctx=None):
    return _parent(argument, ctx, (AGENT,), 'адресат — не агент-предок вызывающего в его комнате',
                   'the target is not an agent ancestor of the caller in its room')


def is_parent_tool_of_caller(argument, ctx=None):
    return _parent(argument, ctx, TOOL_KINDS, 'адресат — не тул-предок вызывающего в его комнате',
                   'the target is not a tool ancestor of the caller in its room')


def is_nearest_parent_agent_of_caller(argument, ctx=None):
    return _nearest_parent(argument, ctx, True, 'адресат — не ближайший живой агент-предок вызывающего',
                           'the target is not the nearest live agent ancestor of the caller')


def is_nearest_parent_tool_of_caller(argument, ctx=None):
    return _nearest_parent(argument, ctx, False, 'адресат — не ближайший живой тул-предок вызывающего',
                           'the target is not the nearest live tool ancestor of the caller')


def _child(argument, ctx, nearest, ru, en):
    target_id, why = _target(argument, ctx)
    if why is not None:
        return why
    caller = _caller(ctx)
    target, why = _alive(target_id, ctx)
    if why is not None:
        return why
    _sender, why = _alive(caller, ctx)
    if why is not None:
        return why
    if target.lineage and target.id != caller and is_agent(target):
        if nearest:
            parent = nearest_ancestor(target.lineage, agents=True, tools=False, room_id=target.room_id,
                                      lookup=ctx.find_ancestor)
            if parent is not None and parent.id == caller:
                return True
        elif _in_lineage(target, caller, (AGENT,)):
            return True
    return kit.fail(ctx, ru, en)


def is_child_agent_of_caller(argument, ctx=None):
    return _child(argument, ctx, False, 'адресат — не агент-потомок вызывающего в его комнате',
                  'the target is not an agent descendant of the caller in its room')


def is_nearest_child_agent_of_caller(argument, ctx=None):
    return _child(argument, ctx, True, 'адресат — не прямой подагент вызывающего (его ближайший живой агент-предок — '
                                       'не вызывающий)',
                  'the target is not a direct subagent of the caller (its nearest live agent ancestor is not the caller)')


def _descriptor(name, body, ru, en):
    return dict(name=name, body=body, schema=(), sync_allowed=True, description=ru, history_safe=True,
                prose={'ru': lambda params, text=ru: text, 'en': lambda params, text=en: text})


ASSERTIONS = (
    _descriptor(IS_CALLER, is_caller, 'идентификатор вызывающей активности', 'the calling activity’s identifier'),
    _descriptor(PARENT_AGENT, is_parent_agent_of_caller, 'агент-предок вызывающего в его комнате (любое поколение)',
                'an agent ancestor of the caller in its room (any generation)'),
    _descriptor(PARENT_TOOL, is_parent_tool_of_caller, 'тул-предок вызывающего в его комнате (любое поколение)',
                'a tool ancestor of the caller in its room (any generation)'),
    _descriptor(NEAREST_PARENT_AGENT, is_nearest_parent_agent_of_caller,
                'ближайший живой агент-предок вызывающего (тот, кого называет get_alive_parent_id)',
                'the nearest live agent ancestor of the caller (the one get_alive_parent_id names)'),
    _descriptor(NEAREST_PARENT_TOOL, is_nearest_parent_tool_of_caller,
                'ближайший живой тул-предок вызывающего (get_alive_parent_id с tools=true)',
                'the nearest live tool ancestor of the caller (get_alive_parent_id with tools=true)'),
    _descriptor(CHILD_AGENT, is_child_agent_of_caller, 'агент-потомок вызывающего в его комнате (любое поколение)',
                'an agent descendant of the caller in its room (any generation)'),
    _descriptor(NEAREST_CHILD_AGENT, is_nearest_child_agent_of_caller,
                'прямой подагент вызывающего: его ближайший живой агент-предок — вызывающий',
                'a direct subagent of the caller: its nearest live agent ancestor is the caller'),
)
