# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Журнал действий человека в окне — в состоянии модуля для снимков (решение владельца 02.11; письмо сессии модулей
«действия человека в кадрах снимков»).

Нажатие пункта меню живёт только в окне и на сервере gui; в мир попадает лишь то, что пункт сделал потом. Чтобы
трасса (рекордер, отладка) видела, что жал человек, модуль копит нажатия в кольце и отдаёт их в своём состоянии для
кадров: рекордер пишет состояние модуля в кадр сам. В окно они вернутся эхом — окно их не читает.

Запись: `seq` (сквозной номер), `time` (секунды эпохи), `kind` (`activity_menu` / `files_menu`), `gui` (id
GUI-активности), `session`, `user`, `module` (кто зарегистрировал пункт; свои пункты gui — `gui`), `item`, цель
(`activity` — id активности; у меню дерева — `entry` и `path`), `error` (текст отказа или `None`). Текстов команд
и секретов нет — только что нажато и чем кончилось.

Кадры снимает несколько контекстов захвата сразу (окна, рекордер, снимки), у каждого — своя память прошлых кадров.
Поэтому «отдать и обнулить» нельзя: журнал — кольцо последних `[journal].keep` записей, `get_i_state` отдаёт его
целиком, `get_p_state` — записи с номером больше последнего, отданного этому же контексту (из `prev_i` /
`prev_p_list`); нового нет — `None`. Переполнение — старые выпадают: это журнал отладки, не учёт.

Зовётся из обработчиков команд окна (вне замка); чтение для кадра — под замком снимка: только снимок словаря."""
from kernel.acts import names as act_names

from modules.gui import state

ACTIVITY_MENU = 'activity_menu'
FILES_MENU = 'files_menu'
KEY = 'journal'


def record(kind, command, gui, *, module, item, error=None, **target):
    """Дописать нажатие. `command` — контекст команды окна (сессия, пользователь); `gui` — id GUI-активности сервера;
    `target` — цель (activity / entry, path)."""
    keep = state.SETTINGS.journal.keep if state.SETTINGS is not None else 0
    if keep <= 0:
        return
    seq = state.JOURNAL_SEQ.increment() + 1
    entry = {'seq': seq, 'time': state.CTX.kernel_get_act_atomic(act_names.WALL_CLOCK_ACT_NAME).run().value,
             'kind': kind, 'gui': getattr(gui, 'value', gui), 'session': getattr(command.session, 'id', None),
             'user': command.user, 'module': module, 'item': item,
             'error': None if error is None else str(error)}
    entry.update({name: value for name, value in target.items()})
    state.JOURNAL.set(seq, entry)
    for old in sorted(key for key, _ in state.JOURNAL.snapshot())[:-keep]:
        state.JOURNAL.try_remove(old)


def entries(after=0):
    """Записи журнала с номером больше `after`, по порядку."""
    return [entry for seq, entry in sorted(state.JOURNAL.snapshot()) if seq > after]


def last_seq(prev_i, prev_p_list):
    """Последний номер, уже отданный этому контексту захвата: из самого свежего его прошлого состояния."""
    for value in reversed(list(prev_p_list or ())):
        found = _last(value)
        if found is not None:
            return found
    found = _last(prev_i)
    return found if found is not None else 0


def _last(value):
    if not isinstance(value, dict):
        return None
    items = value.get(KEY) or ()
    return items[-1]['seq'] if items else None
