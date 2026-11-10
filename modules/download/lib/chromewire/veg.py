# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Вегетативная защита: организм (серотонин и кортизол) и контекст процесса.

Организм (`Creature`) перенесён из archivelib (того же автора) почти без изменений, чтобы одно и то же
существо можно было провести сквозь несколько библиотек: «скачать → распаковать → разобрать». Подходит и
организм вызывающего — любой объект с методами stress / charge / release / descend / ascend.

Коротко (подробно — канон «Вегетативная система безопасности»):
  * серотонин — запас работы и терпимости; целое; только вниз; кончился — SerotoninExhausted;
  * кортизол — пик одновременно живой памяти; растёт перед выделением, спадает при освобождении;
    упёрся в потолок — CortisolCeiling;
  * любая операция стоит не меньше единицы; списал — проверил; цена растёт с номером операции (упорство)
    и с глубиной (вложенность); база не зависит от размера входа; расчёт цены сам не смеет быть тяжёлым.

Сетевая специфика (своё поверх канона) — в `Process`:
  * **ожидание как страх.** Канон «не меряет время», но сетевой стек живёт во времени: враг может не
    слать много, а слать медленно (по байту раз в 29 секунд — каждая операция укладывается в срок двери).
    Процесс смотрит на часы двери (`doors.now`) и копит «простой»: прошедшее время минус кредит за
    принятые байты (честный поток — не меньше 1 КиБ/с). Каждый приём списывает (простой / 10 мин)^4 · 10^6:
    минута простоя — копейки, десять минут — больно, полчаса — насмерть;
  * **местные страхи.** Пустая болтовня сервера (PING, лишние SETTINGS, пустые кадры, 1xx, служебные
    записи TLS), попытки подписи при построении цепочки, докачки AIA — у каждого вида свой счётчик в
    процессе и своя экспонента «до порога даром, за порогом лавиной». Порог = честное тяжёлое × 10.

Процесс — это глагол: рукопожатие, один запрос с чтением ответа. Сессия (`chromewire.Session`) даёт
одно существо на все процессы внутри `with`.
"""

import math
from dataclasses import dataclass

from ._const import FrozenMap
from .errors import CortisolCeiling, SerotoninExhausted

__all__ = ['Creature', 'Limits', 'KIB_SHIFT', 'own_creature', 'own_process', 'Process', 'FEARS', 'float_cost',
           'exp_cost']

# масштаб штрафа вложенности (фиксированная точка) и страж бесконечности (из archivelib)
_PEN_SCALE = 1000
_PEN_CAP = 10 ** 15

# Атом данных стоит много меньше единицы: байты платят по единице за КиБ (n >> KIB_SHIFT) плюс единица
# за кусок. При базе 256M серотонин начинает ощутимо кусаться к ~200 ГБ трафика за процесс/сессию.
KIB_SHIFT = 10

# Страж бесконечности для цен на float: штраф 10^15 выжигает любой запас; больше не нужно.
_FLOAT_CAP = 1e15


def exp_cost(exponent, base) -> int:
    """base^exponent как целая цена, без переполнения: через логарифм, с потолком 10^15."""
    if not exponent > 0:
        return 1 if exponent == 0 else 0
    e = exponent * math.log(base)
    if e >= math.log(_FLOAT_CAP):
        return int(_FLOAT_CAP)
    return int(math.exp(e))


def float_cost(x) -> int:
    """Цена из float → неотрицательное целое с потолком (страж бесконечности и NaN)."""
    if not x > 0:          # и NaN, и отрицательное
        return 0
    if x >= _FLOAT_CAP:
        return int(_FLOAT_CAP)
    return int(x)


@dataclass
class Limits:
    """Инстинкты организма — конфигурация без состояния (числа — из archivelib, общие для библиотек)."""

    max_memory: int = 512 * 1024 * 1024     # потолок кортизола, байт
    cortisol_mult: float = 1.0
    serotonin_base: int = 256_000_000       # плоская база, НЕ от размера входа
    serotonin_mult: float = 1.0
    persist_gate: int = 100_000_000         # упорство: до гейта даром, за ним (N/гейт)^степень
    persist_pow: int = 4
    nest_floor: int = 24                    # вложенность: ниже порога штраф не растёт
    nest_num: int = 111
    nest_den: int = 100


def own_creature(creature):
    """Самовооружённость слоя: не протянули организм — слой рождает свой."""
    return Creature() if creature is None else creature


class Creature:
    """Существо процесса (перенесено из archivelib). Тащится насквозь одним объектом, без глобалок."""

    __slots__ = ('_ticks', '_ceil', '_live', '_peak', '_num', '_den', '_nfloor', '_pstack',
                 '_opcount', '_pgate', '_ppow', '_pden')

    def __init__(self, limits=None, serotonin_mult=None, cortisol_mult=None):
        if limits is None:
            limits = Limits()
        smult = float(limits.serotonin_mult if serotonin_mult is None else serotonin_mult)
        if not smult >= 0.0:
            smult = 0.0
        self._ticks = int(int(limits.serotonin_base) * min(smult, 1e6))
        cmult = float(limits.cortisol_mult if cortisol_mult is None else cortisol_mult)
        if not cmult >= 0.0:
            cmult = 0.0
        self._ceil = int(int(limits.max_memory) * min(cmult, 1e6))
        self._live = 0
        self._peak = 0
        self._num = int(limits.nest_num)
        self._den = int(limits.nest_den)
        self._nfloor = int(limits.nest_floor)
        self._pstack = [_PEN_SCALE]
        self._opcount = 0
        self._pgate = int(limits.persist_gate)
        self._ppow = int(limits.persist_pow)
        self._pden = self._pgate ** self._ppow

    # --- серотонин ---
    def stress(self, n, op='op'):
        """Списать до операции: собственный вес × штраф вложенности (не меньше 1), затем упорство."""
        self._opcount += 1
        if n < 0:
            n = 0
        pen = self._pstack[-1]
        cost = (n * pen) // _PEN_SCALE
        if cost < n:
            cost = n
        if cost < 1:
            cost = 1
        self._ticks -= cost
        if self._ticks < 0:
            raise SerotoninExhausted(op, 'запас работы исчерпан')
        nop = self._opcount
        if nop > self._pgate:
            extra = (nop ** self._ppow) // self._pden
            if extra:
                self._ticks -= extra
                if self._ticks < 0:
                    raise SerotoninExhausted(op, 'упорство: поток операций')

    # --- вложенность ---
    def descend(self, op='descend'):
        self.stress(2, op)
        depth = len(self._pstack) - 1
        if depth >= self._nfloor:
            nxt = (self._pstack[-1] * self._num) // self._den
            if nxt > _PEN_CAP:
                nxt = _PEN_CAP
            if nxt < self._pstack[-1]:
                nxt = self._pstack[-1]
            self._pstack.append(nxt)
        else:
            self._pstack.append(self._pstack[-1])

    def ascend(self):
        if len(self._pstack) > 1:
            self._pstack.pop()

    # --- кортизол ---
    def charge(self, n, op='alloc'):
        """Зарезервировать n живых байт ДО выделения; превышение потолка — паника."""
        if n < 0:
            raise ValueError(f'отрицательный размер выделения: {n}')
        new_live = self._live + n
        if new_live > self._ceil:
            raise CortisolCeiling(op, f'живой памяти {new_live} > потолка {self._ceil}')
        self._live = new_live
        if new_live > self._peak:
            self._peak = new_live

    def release(self, n):
        self._live -= n
        if self._live < 0:
            self._live = 0

    # --- отчётность ---
    @property
    def serotonin(self):
        return self._ticks

    @property
    def cortisol_live(self):
        return self._live

    @property
    def cortisol_peak(self):
        return self._peak

    @property
    def cortisol_ceiling(self):
        return self._ceil

    @property
    def depth(self):
        return len(self._pstack) - 1


# Местные страхи процесса: вид → (порог, основание). До порога — даром; за порогом каждое событие
# стоит основание^(n − порог). Пороги — честное тяжёлое × 10 (метод §10 канона):
#   chatter  — служебная болтовня h2 без пользы (PING, SETTINGS, PRIORITY, неизвестные кадры, пустые DATA,
#              кадры для брошенных потоков): честно — единицы на запрос, тяжело — десятки → 100;
#   info     — ответы 1xx: честно 0–1, тяжело 2 (100 + 103) → 20;
#   tls_misc — служебные записи TLS после рукопожатия (NewSessionTicket, KeyUpdate, пустые данные,
#              предупреждения): честно 2–4 на соединение → 50;
#   sigcheck — попытки проверить подпись при построении цепочки: честно 2–5, с кросс-подписями ~20 → 200;
#   aia      — докачки сертификатов: честно 0–1, тяжело 3 → 30;
#   hline    — строки головы HTTP/1.1: честно десятки, тяжело ~300 (куки) → 3000.
FEARS = FrozenMap({
    'chatter': (100, 1.05),
    'info': (20, 2.0),
    'tls_misc': (50, 1.1),
    'sigcheck': (200, 1.15),
    'aia': (30, 2.0),
    'hline': (3000, 1.01),
})

# Ожидание: кредит за байты (честный поток не медленнее этого) и форма страха.
STALL_RATE = 1024.0        # байт/с
STALL_POINT = 600.0        # секунд простоя, где начинает больно кусаться (тяжёлое честное 60 с × 10)
STALL_SCALE = 1e6


class Process:
    """Контекст одного процесса (рукопожатие или запрос): существо + время + местные страхи.

    Существо может быть общим (сессия), всё остальное — своё у процесса.
    """

    __slots__ = ('creature', 'name', '_clock', '_t0', '_bytes', '_counts')

    def __init__(self, creature, clock, name):
        self.creature = creature
        self.name = name
        self._clock = clock
        self._t0 = None
        self._bytes = 0
        self._counts = {}
        creature.stress(1, name)          # процесс начался — уже чего-то стоит

    def stress(self, n, op):
        self.creature.stress(n, op)

    def charge(self, n, op):
        self.creature.charge(n, op)

    def release(self, n):
        self.creature.release(n)

    def descend(self, op):
        self.creature.descend(op)

    def ascend(self):
        self.creature.ascend()

    def fear(self, kind, op):
        """Местный страх: событие вида kind. Пол в единицу, затем экспонента за порогом."""
        n = self._counts.get(kind, 0) + 1
        self._counts[kind] = n
        self.creature.stress(1, op)
        gate, base = FEARS[kind]
        if n > gate:
            # показатель — счётчик процесса (оплачен по единице за событие); цена — через логарифм, с потолком
            self.creature.stress(exp_cost(n - gate, base), op)

    def bits(self, value, free_bits, op):
        """Гейт по числу бит (§14 канона): списать max(биты − free_bits, 0)^2 до любой арифметики."""
        b = value.bit_length() if isinstance(value, int) else len(value) * 8
        over = b - free_bits
        self.creature.stress(over * over if over > 0 else 0, op)

    def network(self, nbytes, op):
        """Приём/отправка куска: единица + по КиБ; затем страх ожидания по часам двери."""
        self.creature.stress(1 + (nbytes >> KIB_SHIFT), op)
        self._bytes += nbytes
        now = self._clock()
        if not isinstance(now, (int, float)) or now != now:
            return
        if self._t0 is None or now < self._t0:
            self._t0 = now           # часы пошли назад — не повод для возврата или паники; начнём отсюда
            return
        stall = (now - self._t0) - self._bytes / STALL_RATE
        if stall > 0:
            r = stall / STALL_POINT
            cost = _FLOAT_CAP if r > 1e4 else r * r * r * r * STALL_SCALE   # (простой/точка)^4 · масштаб
            self.creature.stress(float_cost(cost), op + ': ожидание')


def _no_clock():
    return None


def own_process(proc, name, clock=None):
    """Самовооружённость слоя, который вызвали без процесса: рождается свой (своё существо)."""
    if proc is not None:
        return proc
    return Process(Creature(), clock or _no_clock, name)
