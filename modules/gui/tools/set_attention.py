# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тул `set_attention` (решение владельца 28.10): попросить внимания человека к своей ноде в окне.

Тело ставит вызвавшей активности (эмиттеру своей инструментальной) полулокальную мету модуля gui `gui.attention` =
`{blink, icon}`; оба выключены (`blink = false`, `icon = none`) — мету снимает. Больше тул ничего не делает: окно смотрит
на мету и, пока она есть и активность жива, мигает её нодой и показывает у края экрана значок, указывающий на неё, когда
нода за краем (`frontend/src/views/graph/attention.js`). У большинства активностей меты нет — окну нечего делать.

Аргументы необязательные: `blink` — `true` / `false` (умолчание `true`), `icon` — `arrow` / `question` / `none`
(умолчание `arrow`). Выключить — `set_attention(blink = false, icon = none)`."""
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.tools import ToolArgument

from modules.gui import state
from modules.gui import texts

NAME = 'set_attention'
GROUP = 'gui'
KEY = 'gui.attention'
ICONS = ('arrow', 'question', 'none')
FLAGS = {'true': True, 'false': False}


def _flag(value, default):
    if value is None or str(value).strip() == '':
        return default, None
    flag = FLAGS.get(str(value).strip().casefold())
    if flag is None:
        return None, texts.refusal('bad_flag', name='blink', value=value)
    return flag, None


async def body(blink=None, icon=None):
    ctx = state.CTX
    me = ctx.kernel_get_current_activity_atomic()
    on, refusal = _flag(blink, True)
    if refusal is not None:
        return refusal
    icon = str(icon).strip().casefold() if icon is not None and str(icon).strip() else 'arrow'
    if icon not in ICONS:
        return texts.refusal('bad_icon', value=icon, icons=', '.join(ICONS))
    caller_id = ctx.kernel_get_activity_info_atomic(me.id).emitter_id
    caller = ctx.kernel_find_activity_atomic(caller_id) if caller_id is not None else None
    if caller is None:
        return texts.refusal('no_caller')
    if not on and icon == 'none':
        caller.meta.try_delete(AREA_SEMILOCAL, KEY)
        return texts.text('attention_off')
    caller.meta.set(AREA_SEMILOCAL, KEY, {'blink': on, 'icon': icon})
    return texts.text('attention_on', blink='true' if on else 'false', icon=icon)


def descriptor(settings):
    return dict(
        name=NAME,
        description={
            'ru': 'Попросить внимания человека к своей ноде в окне интерфейса: нода мигает, а когда она за краем '
                  'экрана — у края мигает значок, указывающий на неё. Выключить — blink = false, icon = none.',
            'en': 'Ask for the human\'s attention to your node in the interface window: the node blinks, and when it '
                  'is off screen, a blinking icon at the edge points to it. Turn off — blink = false, icon = none.'},
        arguments=(
            ToolArgument('blink', 'text', {'ru': 'мигать нодой: true / false (умолчание true)',
                                           'en': 'blink the node: true / false (default true)'}, optional=True),
            ToolArgument('icon', 'text', {'ru': 'значок у края экрана: arrow / question / none (умолчание arrow)',
                                          'en': 'the icon at the screen edge: arrow / question / none (default arrow)'},
                         optional=True),
        ),
        group=GROUP, required=False, external=False, default_timeout=30)


TOOLS = ((NAME, descriptor, body),)
