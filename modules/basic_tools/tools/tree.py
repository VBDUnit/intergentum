# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`list_descendants` (арх §7, ТЗ 2.6 §2.8): дерево живых потомков вызвавшего по родословной в пределах комнаты
(дверь ядра К-5: внуки через умерший тул-посредник видны), поколения — по живым звеньям, комнаты — листья, глубже
предела — многоточие; флаги фильтруют печать, не дерево."""
from kernel.activities.errors import ActivityNotFoundError
from kernel.entities.activity import AGENT, ROOM, TOOL
from modules.basic_tools import state
from modules.basic_tools.lib import texts
from modules.basic_tools.lib.common import argument, find, kind_of, me, name_of, parse_flag, parse_positive

ELLIPSIS = '…'
INDENT = '  '
DEFAULT_GENERATIONS = 2


def build_tree(caller_id, activities):
    """Дети по ближайшему живому предку из множества потомков (иначе — сам вызвавший)."""
    known = {activity.id: activity for activity in activities}
    children = {caller_id: []}
    for activity in activities:
        parent = caller_id
        for card in reversed(activity.lineage):
            if card.activity_id in known:
                parent = card.activity_id
                break
        children.setdefault(parent, []).append(activity)
    return children


def render(children, node_id, depth, max_depth, show, lines):
    for child in children.get(node_id, ()):
        kind = kind_of(child)
        if show[kind]:
            lines.append(INDENT * depth + name_of(child))
        if children.get(child.id):
            if depth + 1 >= max_depth:
                lines.append(INDENT * (depth + 1) + ELLIPSIS)
            else:
                render(children, child.id, depth + 1, max_depth, show, lines)


async def list_descendants(max_generations=None, agents=None, tools=None, rooms=None):
    me_activity = me()
    depth, refusal = parse_positive('max_generations', max_generations, DEFAULT_GENERATIONS)
    if refusal is not None:
        return refusal
    show = {}
    for name, value, kind in (('agents', agents, AGENT), ('tools', tools, TOOL), ('rooms', rooms, ROOM)):
        flag, refusal = parse_flag(name, value, True)
        if refusal is not None:
            return refusal
        show[kind] = flag
    caller = me_activity.emitter_id
    try:
        ids = state.CTX.kernel_get_descendants_atomic(caller)
    except ActivityNotFoundError:
        return texts.refusal('caller_gone')
    activities = [activity for activity in (find(i) for i in ids) if activity is not None and activity.id != me_activity.id]
    if not activities:
        return texts.text('no_descendants')
    lines = []
    render(build_tree(caller, activities), caller, 0, int(depth), show, lines)
    return '\n'.join(lines) if lines else texts.text('no_descendants')


LIST_DESCENDANTS = dict(
    name='list_descendants',
    description={'ru': 'Дерево твоих живых потомков в комнате: id, вид, имя тула; комнаты — листья; глубже предела — «…».',
                 'en': 'The tree of your live descendants in the room: id, kind, tool name; rooms are leaves; «…» beyond the depth.'},
    arguments=(argument('max_generations', 'глубина по живым поколениям (по умолчанию 2)',
                        'depth in live generations (default 2)', optional=True),
               argument('agents', 'показывать агентные (по умолчанию true)', 'show agents (default true)', optional=True),
               argument('tools', 'показывать инструментальные (по умолчанию true)', 'show tools (default true)', optional=True),
               argument('rooms', 'показывать комнаты (по умолчанию true)', 'show rooms (default true)', optional=True)),
    required=False, default_timeout=95)

TOOLS = ((LIST_DESCENDANTS, list_descendants),)
