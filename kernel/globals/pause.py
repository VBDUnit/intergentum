# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Рабочие часы процесса — монотонное время без времени, проведённого на паузе мира (ТЗ 1.15з §2.2; вердикты 1 и 6).

Пауза — флаг `kernel_pause` своего хранилища (арх 040 §5.1). Процессный ребёнок видит флаг соседа в общем сегменте, но
события о чужой записи не получает, контейнер — с лагом зеркала; поэтому каждый процесс сам замечает переходы флага и
копит своё «стояли»: часы честны тому, кто по ним меряет (контейнер стоит с того момента, как узнал о паузе).

Своих часов и своего чтения флага у класса нет: момент даёт вызывающий (тело акта `sys.time.work` — монотонные часы
ОС), флаг — функция чтения из карантина ядра (её кладёт тело `global.var.open`; без журнала чтений: акт звать акт
не может). Переход замечается при каждом чтении часов; наблюдатель менеджера читает их раз в период опроса,
поэтому погрешность — не больше периода. На переходе «стояли → идём» — обратный вызов `on_resumed` (будит ждущих
снятия; зовётся из любого потока, после отпуска замка).

Наблюдения из разных потоков могут прийти не по порядку (поток A прочитал момент раньше, флаг — позже потока B):
применяется только наблюдение не старше последнего применённого — порядок переходов не ломается гонкой.
"""
from kernel.globals.values import PAUSE_FLAG_KEY
from sync.base import LEVEL_META, holders_alive_sanity
from sync.locks import Lock


def read_pause_flag(quarantine):
    """Флаг паузы своего хранилища функцией, которую положило тело `global.var.open` (хранилище трогает только код
    актов `global.var.*`); хранилища нет — паузы нет."""
    found, reader = quarantine.try_get(PAUSE_FLAG_KEY)
    return bool(reader()) if found else False


class PauseClock:
    """Накопитель простоя процесса: `work(now)` — рабочие секунды на момент `now` монотонных часов."""

    __slots__ = ('_read_flag', '_on_resumed', '_lock', '_sanity', '_last', '_since', '_stood')

    def __init__(self, read_flag, on_resumed):
        self._read_flag = read_flag
        self._on_resumed = on_resumed
        #: Замок самого внутреннего уровня: под ним — сравнения и сложения, чужих замков нет (флаг читается до него).
        self._lock = Lock('globals.pause_clock', level=LEVEL_META, floor_check=False)
        self._sanity = holders_alive_sanity(self._lock)
        self._last = None          # момент последнего применённого наблюдения
        self._since = None         # начало текущей паузы (стоим) или None (идём)
        self._stood = 0.0          # сколько процесс простоял за прошлые паузы

    def work(self, now):
        paused = bool(self._read_flag())
        resumed = False
        with self._lock.held(self._sanity):
            if self._last is None or now >= self._last:
                self._last = now
                if paused and self._since is None:
                    self._since = now
                elif not paused and self._since is not None:
                    self._stood += now - self._since
                    self._since = None
                    resumed = True
            standing = now - self._since if self._since is not None and now > self._since else 0.0
            value = now - self._stood - standing
        if resumed:
            self._on_resumed()
        return value

    def debug_snapshot(self):
        with self._lock.held(self._sanity):
            return {'paused': self._since is not None, 'stood': self._stood}
