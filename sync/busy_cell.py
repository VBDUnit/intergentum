# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ячейка занятости сущности реестра (ТЗ 1.15ж, пакет 2.1: MM-01, MM-05б, MM-07).

Одно атомарное слово на сущность: число входов (исполнений) и два бита закрытия. `CLOSED` — идёт удаление: новых
входов нет, снимается отменой удаления; `RETIRED` — закрыта выгрузкой владельца: назад не открывается никем (отмена
чужого удаления бит выгрузки не трогает). Вход — один `compare_exchange` против текущего слова: закрытие, вставшее
между чтением и заменой, роняет замену, и вход перечитывает слово — проскока «вошёл в снятое» нет по построению.
Кто снимает сущность, тот сначала закрывает ячейку: атомарное удаление — только пустую (`try_close`: занятая —
`CLOSE_BUSY`, уже закрытая пустая — `CLOSE_ALREADY`, её снимают без ошибки), удаление с ожиданием и выгрузка —
безусловно (`close` / `retire`), принудительное снятие — тоже. Ожидание «ушёл последний» — у владельца ячейки:
`leave` говорит, что ушёл последний из закрытой, и владелец будит ждущих своим событием. Занятость, которую ячейка
не считает (живые активности тула), владелец проверяет своим предикатом — ячейка тогда несёт только биты.
"""
from sync.atomic import Atomic

#: Биты закрытия и шаг счётчика входов.
CLOSED = 1
RETIRED = 2
_FLAGS = CLOSED | RETIRED
_STEP = 4

#: Исходы `try_close`.
CLOSE_DONE = 'done'
CLOSE_ALREADY = 'already'
CLOSE_BUSY = 'busy'


class BusyCell:
    """Входы и биты закрытия в одном слове; все операции — неблокирующие, из любого потока."""

    __slots__ = ('_state',)

    def __init__(self):
        self._state = Atomic(0)

    def try_enter(self):
        """Войти, если ячейка открыта: `True` — вошёл (обязателен `leave`); `False` — закрыта."""
        state = self._state
        while True:
            value = state.get()
            if value & _FLAGS:
                return False
            if state.compare_exchange(value, value + _STEP) == value:
                return True

    def leave(self):
        """Выйти; вернуть, ушёл ли последний из закрытой ячейки — владельцу пора будить ждущих снятия."""
        after = self._state.add(-_STEP) - _STEP
        if after < 0:
            raise RuntimeError('выход из ячейки занятости без входа')
        return bool(after & _FLAGS) and after >> 2 == 0

    def try_close(self):
        """Закрыть пустую ячейку: `CLOSE_DONE`; занятую не закрывать — `CLOSE_BUSY`; уже закрытую пустую —
        `CLOSE_ALREADY` (закрыл кто-то раньше — выгрузка или удаление с ожиданием — снимать можно)."""
        state = self._state
        while True:
            value = state.get()
            if value >> 2:
                return CLOSE_BUSY
            if value & _FLAGS:
                return CLOSE_ALREADY
            if state.compare_exchange(value, value | CLOSED) == value:
                return CLOSE_DONE

    def close(self):
        """Закрыть безусловно (удаление с ожиданием работающих); вернуть, была ли ячейка открыта до этого."""
        state = self._state
        while True:
            value = state.get()
            if value & _FLAGS:
                return False
            if state.compare_exchange(value, value | CLOSED) == value:
                return True

    def retire(self):
        """Закрыть выгрузкой владельца: бит `RETIRED` не снимает никто."""
        state = self._state
        while True:
            value = state.get()
            if value & RETIRED or state.compare_exchange(value, value | RETIRED) == value:
                return

    def reopen(self):
        """Снять бит удаления (удаление отменено); закрытая выгрузкой остаётся закрытой. Вернуть, открыта ли теперь."""
        state = self._state
        while True:
            value = state.get()
            if not value & CLOSED or state.compare_exchange(value, value & ~CLOSED) == value:
                return not value & RETIRED

    @property
    def entries(self):
        return self._state.get() >> 2

    @property
    def closed(self):
        return bool(self._state.get() & _FLAGS)

    @property
    def retired(self):
        return bool(self._state.get() & RETIRED)

    @property
    def idle_closed(self):
        """Закрыта и пуста — снимать можно."""
        value = self._state.get()
        return bool(value & _FLAGS) and value >> 2 == 0

    def debug_snapshot(self):
        value = self._state.get()
        return {'entries': value >> 2, 'closed': bool(value & CLOSED), 'retired': bool(value & RETIRED)}

    def __repr__(self):
        return f'BusyCell({self.debug_snapshot()})'


__all__ = ['BusyCell', 'CLOSE_DONE', 'CLOSE_ALREADY', 'CLOSE_BUSY', 'CLOSED', 'RETIRED']
