# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Рабочие часы процесса — монотонное время без времени, проведённого на паузе мира (ТЗ 1.15з §2.2; вердикты 1 и 6).

Пауза — флаг `kernel_pause` своего хранилища (арх 040 §5.1). Процессный ребёнок видит флаг соседа в общем сегменте, но
события о чужой записи не получает, контейнер — с лагом зеркала; поэтому каждый процесс сам замечает переходы флага и
копит своё «стояли»: часы честны тому, кто по ним меряет (контейнер стоит с того момента, как узнал о паузе).

Своих часов и своего чтения флага у класса нет. Переходы отмечает `observe(момент, флаг)` — тело приватного акта
`global.var.pause_observe` (прочитало флаг из хранилища, момент — монотонные часы ОС); его зовут наблюдатель менеджера
раз в период опроса, свои постановка и снятие паузы, точное чтение флага `kernel_is_world_paused_atomic`. Чтение часов
`work(момент)` — тело акта `sys.time.work` — только арифметика: чтение флага из общей памяти стоит сотни микросекунд, а
часы читают на каждом сроке. Погрешность — не больше периода опроса. На переходе «стояли → идём» — обратный вызов
`on_resumed` (будит ждущих снятия; зовётся из любого потока, после отпуска замка). Переход наблюдение возвращает:
события «взяли / сняли паузу» рождает по нему менеджер (тело акта ядра не знает).

Наблюдения из разных потоков могут прийти не по порядку (поток A прочитал момент раньше, флаг — позже потока B):
применяется только наблюдение не старше последнего применённого — порядок переходов не ломается гонкой.
"""
from sync.base import LEVEL_META, holders_alive_sanity
from sync.locks import Lock


class PauseClock:
    """Накопитель простоя процесса: `observe` — переход флага, `work` — рабочие секунды, `paused` — замеченное."""

    __slots__ = ('_on_resumed', '_lock', '_sanity', '_last', '_state')

    def __init__(self, on_resumed):
        self._on_resumed = on_resumed
        #: Замок самого внутреннего уровня — только у наблюдений (порядок переходов); чтение часов без замка.
        self._lock = Lock('globals.pause_clock', level=LEVEL_META, floor_check=False)
        self._sanity = holders_alive_sanity(self._lock)
        self._last = None          # момент последнего применённого наблюдения
        #: `(начало текущей паузы или None, простой за прошлые паузы)` — один неизменяемый кортеж: наблюдение
        #: подменяет его целиком, чтение берёт одну ссылку — порванного «начало от одной паузы, простой от другой» нет.
        self._state = (None, 0.0)

    @property
    def paused(self):
        """Замеченное состояние (одно чтение ссылки, без замка): горячий путь — граница шага эффектора — смотрит сюда
        и идёт к точному чтению флага, только если пауза замечена. Опаздывает на паузу соседа не больше периода."""
        return self._state[0] is not None

    def observe(self, now, paused):
        """Наблюдение `(момент, флаг)`: переход — отметка начала паузы или прибавка простоя; старое — без эффекта.
        Возврат — переход: `True` (встали), `False` (пошли), `None` (перехода нет)."""
        changed = None
        with self._lock.held(self._sanity):
            if self._last is not None and now < self._last:
                return None
            self._last = now
            since, stood = self._state
            if paused and since is None:
                self._state = (now, stood)
                changed = True
            elif not paused and since is not None:
                self._state = (None, stood + now - since)
                changed = False
        if changed is False:
            self._on_resumed()
        return changed

    def work(self, now):
        since, stood = self._state
        standing = now - since if since is not None and now > since else 0.0
        return now - stood - standing

    def debug_snapshot(self):
        since, stood = self._state
        return {'paused': since is not None, 'stood': stood}
