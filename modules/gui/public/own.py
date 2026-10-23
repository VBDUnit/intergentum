# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Собственные функции договора модуля gui (арх gui §8 «Вклад в интерфейс»; ТЗ gui §11.4): вкладки «Внешний вид» и
«Сведения», меню «Завершить». Зовутся той же процедурой, что функции любого модуля; зону и рубильник оператора gui
проверил до вызова.

«Внешний вид» — полулокальная мета владельца gui на активности (`gui.color`, `gui.link_to_emitter`, `gui.detached`,
реестр `120`): чистое отображение, ни ядро, ни другие модули её не читают. «Сведения» — только чтение.
«Завершить немедленно» — **не тул**: ручка ядра `kernel_delete_activity_async(id, cancel=True)` (вердикт 22.10: тул
сноса делать запрещено). «Попросить закончить» печатает `send_message` лентой GUI-активности — этап Э5; до него пункт
скрыт."""
import re

from kernel.entities.meta import AREA_SEMILOCAL

from modules.gui import state

LOOK = 'look'
INFO = 'info'
COLOR = re.compile(r'^#[0-9a-fA-F]{6}$')
LINKS = ('attached', 'shown', 'hidden', 'hover')
#: Ключ вкладки → (ключ меты, умолчание).
LOOK_KEYS = {'color': ('gui.color', ''), 'link_to_emitter': ('gui.link_to_emitter', 'attached'),
             'detached': ('gui.detached', False)}
LAUNCH_GUI = 'launch_gui'
ASK_FINISH = 'ask_finish'
FINISH_NOW = 'finish_now'

ERRORS = {
    'color': {'ru': 'цвет — #rrggbb', 'en': 'color is #rrggbb'},
    'link': {'ru': 'линия — одно из attached, shown, hidden, hover', 'en': 'line is one of attached, shown, hidden, hover'},
    'flag': {'ru': 'да или нет', 'en': 'yes or no'},
    'unknown': {'ru': 'такой настройки на вкладке нет', 'en': 'the tab has no such setting'},
    'readonly': {'ru': 'только чтение', 'en': 'read only'},
    'gui': {'ru': 'у самого интерфейса этого пункта нет', 'en': 'the interface itself has no such item'},
    'floor': {'ru': 'оператор этого интерфейса выключил операторский этаж', 'en': 'the operator of this interface turned the operator floor off'},
}


def _text(key, context):
    bank = ERRORS[key]
    return bank.get((context or {}).get('language')) or bank['en']


def _meta(activity_id):
    return state.CTX.kernel_get_activity_meta_atomic(activity_id)


def _info(activity_id):
    return state.CTX.kernel_get_activity_info_atomic(activity_id)


def _look(activity_id):
    meta = _meta(activity_id)
    out = {}
    for key, (name, default) in LOOK_KEYS.items():
        found, value = meta.try_get(AREA_SEMILOCAL, name)
        out[key] = {'value': value if found else default}
    return out


def _running(info):
    if info.created is None:
        return 0
    now = state.CTX.kernel_get_coarse_time_atomic().local
    return max(0, int((now - info.created).total_seconds()))


def _info_tab(activity_id):
    info = _info(activity_id)
    return {'tool': {'value': getattr(info, 'tool_name', None) or '', 'readonly': True},
            'caller': {'value': info.emitter_id.value if info.emitter_id is not None else '', 'readonly': True},
            'running': {'value': _running(info), 'readonly': True}}


async def gui_activity_settings_get(activity_id, tab, context):
    if tab == LOOK:
        return _look(activity_id)
    if tab == INFO:
        return _info_tab(activity_id)
    raise LookupError(f'модуль gui: вкладки «{tab}» нет')


async def gui_activity_setting_get(activity_id, tab, key, context):
    return (await gui_activity_settings_get(activity_id, tab, context)).get(key)


def _check(key, value, context):
    if key == 'color':
        return None if value == '' or (isinstance(value, str) and COLOR.match(value)) else _text('color', context)
    if key == 'link_to_emitter':
        return None if value in LINKS else _text('link', context)
    return None if isinstance(value, bool) else _text('flag', context)


async def gui_activity_settings_set(activity_id, tab, changes, reset, context):
    out = {}
    if tab != LOOK:
        return {key: _text('readonly', context) for key in list(changes) + list(reset)}
    meta = _meta(activity_id)
    for key in reset:
        if key in LOOK_KEYS:
            meta.try_delete(AREA_SEMILOCAL, LOOK_KEYS[key][0])
            out[key] = None
        else:
            out[key] = _text('unknown', context)
    for key, value in changes.items():
        if key not in LOOK_KEYS:
            out[key] = _text('unknown', context)
            continue
        error = _check(key, value, context)
        if error is None:
            name, default = LOOK_KEYS[key]
            if value == default or value == '':
                meta.try_delete(AREA_SEMILOCAL, name)        # умолчание — ключа нет
            else:
                meta.set(AREA_SEMILOCAL, name, value)
        out[key] = error
    return out


def _is_gui(activity_id):
    return getattr(_info(activity_id), 'tool_name', None) == LAUNCH_GUI


async def gui_activity_menu_state(activity_id, items, context):
    gui = _is_gui(activity_id)
    out = {}
    for item in items:
        # «Попросить закончить» печатает тул — этап Э5; самой GUI-активности пунктов нет (арх gui §8).
        visible = not gui and item == FINISH_NOW
        out[item] = {'visible': visible, 'enabled': visible, 'note': None}
    return {'items': out}


async def gui_activity_menu_click(activity_id, item, context):
    if _is_gui(activity_id):
        return _text('gui', context)
    if item == FINISH_NOW:
        if not ((context or {}).get('operator') or {}).get('allow_meta_edit'):
            return _text('floor', context)                   # рубильник [operator] — до ручки ядра (арх gui §8)
        await state.CTX.kernel_delete_activity_async(activity_id, cancel=True)
        return None
    return _text('unknown', context)


FUNCTIONS = (
    ('gui_activity_settings_get', gui_activity_settings_get, 'значения вкладок «Внешний вид» и «Сведения» модуля gui'),
    ('gui_activity_setting_get', gui_activity_setting_get, 'одно значение вкладки модуля gui'),
    ('gui_activity_settings_set', gui_activity_settings_set, 'применить пачку правок вкладки «Внешний вид»'),
    ('gui_activity_menu_state', gui_activity_menu_state, 'состояние пунктов меню «Завершить»'),
    ('gui_activity_menu_click', gui_activity_menu_click, 'нажат пункт меню модуля gui'),
)
