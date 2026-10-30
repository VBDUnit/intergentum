# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Подменю «Отладка» в меню агента и тула (письмо головной сессии 30.10; решение владельца 30.10; навык
`modules/gui.md` §2.6).

Пункты — точки останова на этой ноде: «встать, когда напишет», «…когда исчезнет», «…когда вызовет тул» (агенту) —
нажатие ставит точку, повторное снимает (стоит — в подписи «✓»); «снять точки этой ноды» — виден, когда точки есть,
в подписи — сколько. Точки — пульт оператора, не мир: ставятся напрямую, без тула от имени человека (как во вкладке).
Состояние отвечается из памяти модуля — мгновенно. Видно всем, пока включена настройка `[menu].debug_menu`; самой
ноде GUI окна пунктов нет."""
from kernel.entities.activity import AGENT, TOOL

from modules.recorder import state

PARENT = 'debug'
WROTE = 'debug_wrote'
GONE = 'debug_gone'
TOOL_CALL = 'debug_tool_call'
CLEAR = 'debug_clear'
ITEMS = (PARENT, WROTE, GONE, TOOL_CALL, CLEAR)

TEXTS = {
    'set': {'ru': '✓ стоит', 'en': '✓ set'},
    'count': {'ru': 'точек: {count}', 'en': 'breakpoints: {count}'},
    'gone': {'ru': 'ноды больше нет', 'en': 'the node is gone'},
    'unknown': {'ru': 'неизвестный пункт меню', 'en': 'unknown menu item'},
}


def _text(key, context, **values):
    language = (context or {}).get('language')
    bank = TEXTS[key]
    return (bank.get(language) or bank['en']).format(**values)


def _kind(activity_id):
    activity = state.CTX.kernel_find_activity_atomic(activity_id)
    return getattr(activity, 'kind', None)


def _wanted(item, node, kind):
    """Параметры точки пункта для этой ноды (`None` — пункт этой ноде не подходит)."""
    if item == WROTE:
        return {'kind': 'wrote', 'who': 'agent' if kind == AGENT else 'tool', 'what': 'any', 'list': [node]}
    if item == GONE:
        return {'kind': 'agent_gone' if kind == AGENT else 'tool_gone', 'list': [node]}
    if item == TOOL_CALL and kind == AGENT:
        return {'kind': 'tool_appeared', 'by': [node]}
    return None


def _same(item, wanted):
    """Точка — та самая, что ставит пункт (без лишних условий)."""
    args = item.condition.to_value()
    if item.condition.KIND != wanted['kind']:
        return False
    return all(args.get(key) == value for key, value in wanted.items() if key != 'kind') and \
        not any(args.get(key) for key in ('list', 'by') if key not in wanted)


def _mentions(item, node):
    args = item.condition.to_value()
    return any(node in (args.get(key) or ()) for key in ('list', 'by'))


def _of(node):
    return [item for item in state.BREAKPOINTS.ordered() if _mentions(item, node)]


async def gui_activity_menu_state(activity_id, items, context):
    node = str(activity_id)
    kind = _kind(activity_id)
    shown = state.SETTINGS.menu.debug_menu and kind in (AGENT, TOOL) and node != (context or {}).get('gui')
    mine = _of(node) if shown else []
    out = {}
    for item in items:
        visible, note = False, None
        if shown and item == PARENT:
            visible = True
        elif shown and item == CLEAR:
            visible = bool(mine)
            note = _text('count', context, count=len(mine)) if mine else None
        elif shown and item in (WROTE, GONE, TOOL_CALL):
            wanted = _wanted(item, node, kind)
            visible = wanted is not None
            if visible and any(_same(bp, wanted) for bp in mine):
                note = _text('set', context)
        out[item] = {'visible': visible, 'enabled': visible, 'note': note}
    return {'items': out}


async def gui_activity_menu_click(activity_id, item, context, *, action=None):
    node = str(activity_id)
    kind = _kind(activity_id)
    if kind not in (AGENT, TOOL):
        return _text('gone', context)
    breakpoints = state.BREAKPOINTS
    if item == CLEAR:
        for bp in _of(node):
            breakpoints.remove(bp.id)
        return None
    wanted = _wanted(item, node, kind)
    if wanted is None:
        return _text('unknown', context)
    existing = [bp for bp in _of(node) if _same(bp, wanted)]
    if existing:
        for bp in existing:
            breakpoints.remove(bp.id)
    else:
        breakpoints.add(wanted)
    return None


FUNCTIONS = (
    ('gui_activity_menu_state', gui_activity_menu_state, 'состояние подменю «Отладка» меню ноды'),
    ('gui_activity_menu_click', gui_activity_menu_click, 'нажат пункт подменю «Отладка»: поставить или снять точку'),
)
