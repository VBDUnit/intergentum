# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модель вкладки (ТЗ `TZ_module_recorder` §7.1; навык `modules/custom_tabs.md` §3.1).

Модель маленькая и всегда готовая: функции снимков её только отдают. Пишут её и синхронные обработчики под замком
ядра, и задачи вне замка — поэтому модель лежит неизменяемой ячейкой `Cell(часы, ключ → значение, ключ → версия)` в
`Atomic` и меняется копией со «сравнить и заменить»: снимок модели всегда согласован (часы и версии из одной ячейки).
I — `{'v': часы, 'model': всё}`; P — `{'v': часы, 'set': ключи новее прошлого кадра этого контекста}`."""
import collections

from modules.recorder import state

Cell = collections.namedtuple('Cell', 'clock values versions')
EMPTY = Cell(0, {}, {})

PAUSED = 'paused'
RECORDING = 'recording'
STORAGE = 'storage'
BREAKPOINTS = 'breakpoints'
RECORDINGS = 'recordings'
WATCHING = 'watching'
#: Идущие упаковки записей в `.tar.xz`: id записи → проценты (решение владельца 02.11).
PACKING = 'packing'
#: Настройки вида для вкладки: `{'freeze_graph': гасить ли анимацию графа, пока тянут ползунок}`.
UI = 'ui'
#: Надпись модуля в верхней плашке окна, пока идёт запись (письмо gui 03.11, договор `status` модели вкладки; пока gui
#: ключ не читает — ничего не делает): `{text: {ru, en}, blink, open_tab}` или `None`.
STATUS = 'status'
RECORDING_STATUS = {'text': {'ru': '● Идёт запись трассы…', 'en': '● Recording the trace…'}, 'blink': True,
                    'open_tab': True}


def set_values(**values):
    """Единственная дверь записи: ключи с новой версией; то же значение — не изменение (P не растёт)."""
    cell_atomic = state.MODEL
    if cell_atomic is None:
        return
    while True:
        cell = cell_atomic.get()
        changed = {key: value for key, value in values.items()
                   if key not in cell.values or cell.values[key] != value}
        if not changed:
            return
        clock = cell.clock + 1
        fresh = Cell(clock, {**cell.values, **changed}, {**cell.versions, **{key: clock for key in changed}})
        if cell_atomic.compare_exchange(cell, fresh) is cell:
            return


def get(key, default=None):
    cell_atomic = state.MODEL
    return default if cell_atomic is None else cell_atomic.get().values.get(key, default)


def i_state():
    cell = state.MODEL.get()
    return {'v': cell.clock, 'model': dict(cell.values)}


def p_state(prev_i, prev_p_list):
    """Изменения после прошлого кадра этого контекста; не менялось — `None`."""
    cell = state.MODEL.get()
    last = prev_p_list[-1] if prev_p_list else prev_i
    if last is None:
        return {'v': cell.clock, 'set': dict(cell.values)}
    since = last['v']
    if since == cell.clock:
        return None
    return {'v': cell.clock, 'set': {key: cell.values[key] for key, version in cell.versions.items() if version > since}}
