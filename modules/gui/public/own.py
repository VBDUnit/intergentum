# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Собственные функции договора модуля gui (арх gui §8 «Вклад в интерфейс»; ТЗ gui §11.4): вкладки «Внешний вид» и
«Сведения», меню «Завершить». Зовутся той же процедурой, что функции любого модуля; зону и рубильник оператора gui
проверил до вызова.

«Внешний вид» — полулокальная мета владельца gui на активности (`gui.color`, `gui.link_to_emitter`, `gui.detached`,
реестр `120`): чистое отображение, ни ядро, ни другие модули её не читают. «Сведения» — только чтение.
«Завершить немедленно» — **не тул**: ручка ядра `kernel_delete_activity_async(id, cancel=True)` (вердикт 22.10: тул
сноса делать запрещено). Корневая активность комнаты и сама комната — одно целое (концепт 030): обычная дверь удаления
на корневой отказывает намеренно (`RootActivityError`), чтобы комнату не снесли случайно; «завершить» корневую — снос её
комнаты своей операцией ядра `kernel_delete_room_long_atomic` (владелец, 30.10). Комнату самого интерфейса так не
снести — это закрыло бы окно, из которого жмут: ни через её корневую активность, ни через саму комнату (она в зоне
окна с 02.11 — ради настроек и пунктов модулей). «Попросить закончить» — просьба сообщением: печать `send_message` (или межкомнатного близнеца
по `[actions].send_message`) лентой GUI-активности через контекст действия пользователя `action`."""
import re

from kernel.activities.errors import ActivityNotFoundError
from kernel.entities.identifiers import Identifier, IdentifierError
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
    'ask_finish': {'ru': 'Пожалуйста, заверши работу: подведи итог и отчитайся.',
                   'en': 'Please wrap up your work: sum up and report.'},
    'not_agent': {'ru': 'попросить закончить можно только агента', 'en': 'only an agent can be asked to finish'},
    'floor': {'ru': 'оператор этого интерфейса выключил операторский этаж', 'en': 'the operator of this interface turned the operator floor off'},
    'own_room': {'ru': 'это комната самого интерфейса: её так не завершить', 'en': 'this is the interface\'s own room: it cannot be finished this way'},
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


def _is_agent(activity_id):
    return _info(activity_id).kind == 'agent'


def _is_own_room(activity_id, context):
    """Активность — комната самого интерфейса (своя комната окна в его зоне, решение владельца 02.11)."""
    return str(activity_id.value) == _gui_room(context)


async def gui_activity_menu_state(activity_id, items, context):
    gui = _is_gui(activity_id)
    agent = _is_agent(activity_id)
    own_room = _is_own_room(activity_id, context)
    out = {}
    for item in items:
        # Самой GUI-активности пунктов нет (арх gui §8); «попросить закончить» — только агенту; своя комната окна
        # «Завершить немедленно» не получает — снесла бы окно, из которого жмут (у корневой — весь мир).
        visible = not gui and ((item == FINISH_NOW and not own_room) or (item == ASK_FINISH and agent))
        out[item] = {'visible': visible, 'enabled': visible, 'note': None}
    return {'items': out}


def _gui_room(context):
    """Комната GUI-активности, из которой жмут (строка id) или None."""
    try:
        gui = Identifier.parse(str((context or {}).get('gui')))
        room = state.CTX.kernel_get_activity_info_atomic(gui).room_id
    except (IdentifierError, ActivityNotFoundError):
        return None
    return str(room.value) if room is not None else None


def _language():
    from modules.gui import texts
    return texts.language()


async def gui_activity_menu_click(activity_id, item, context, *, action=None):
    if _is_gui(activity_id):
        return _text('gui', context)
    if item == ASK_FINISH:
        if not _is_agent(activity_id):
            return _text('not_agent', context)
        tool = 'send_message_interroom' if state.SETTINGS.actions.send_message == 'interroom' else 'send_message'
        request = ERRORS['ask_finish'].get(_language()) or ERRORS['ask_finish']['en']   # агенту — язык системы
        outcome = await action.run_tool_async(tool, {'target_activity_id': activity_id.value, 'text': request})
        return None if outcome['status'] == 'done' else (outcome['text'] or outcome['reason'])
    if item == FINISH_NOW:
        if not ((context or {}).get('operator') or {}).get('allow_meta_edit'):
            return _text('floor', context)                   # рубильник [operator] — до ручки ядра (арх gui §8)
        if _is_own_room(activity_id, context):
            return _text('own_room', context)
        info = _info(activity_id)
        if info.is_root:
            if info.room_id is not None and str(info.room_id.value) == _gui_room(context):
                return _text('own_room', context)
            try:
                state.CTX.kernel_delete_room_long_atomic(info.room_id)
            except ActivityNotFoundError:
                pass                                         # комнату уже снесли — итог тот же
            return None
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
