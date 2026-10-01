# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`ObjectPool` — пул объектов, примитив слоя (арх 006 §5 «пул объектов»; навык §5.4).

`acquire(sanity, quantum) → объект` (свободный есть — отдать; нет — `factory()`; задан `max_total` и все
выданы — ждать `release` по Правилу 3); `release(объект)`
(свободных стало больше `max_idle` + гистерезис → лишние уничтожаются `destructor`'ом до `max_idle`;
меньше `min_idle` − гистерезис → дозаводятся фабрикой до `min_idle`). Всё под замком пула — в том
числе фабрика и деструктор: гонки на выдаче нет по построению. Не путать с пулом воркеров менеджера
мультимодальности (уровень менеджера): здесь — хранилище объектов с фабрикой, и только.
"""
import collections

from sync.base import LEVEL_DEFAULT, holders_alive_sanity, validate_sanity
from sync.locks import Monitor


class ObjectPool:
    def __init__(self, factory, *, destructor=None, min_idle=0, max_idle=None, hysteresis=0, max_total=None,
                 name=None, level=LEVEL_DEFAULT, floor_check=True):
        if not callable(factory):
            raise TypeError('factory пула — вызываемый объект без аргументов')
        if destructor is not None and not callable(destructor):
            raise TypeError('destructor пула — вызываемый объект от одного аргумента или None')
        if max_idle is None:
            max_idle = min_idle        # без явного потолка свободных держим ровно min_idle
        for label, value in (('min_idle', min_idle), ('max_idle', max_idle), ('hysteresis', hysteresis)):
            if not isinstance(value, int) or value < 0:
                raise ValueError(f'{label} — неотрицательное целое, получено {value!r}')
        if max_idle < min_idle:
            raise ValueError(f'max_idle ({max_idle}) меньше min_idle ({min_idle})')
        if max_total is not None and (not isinstance(max_total, int) or max_total < 1):
            raise ValueError(f'max_total — целое ≥ 1 или None (без потолка), получено {max_total!r}')
        if max_total is not None and max_total < min_idle:
            raise ValueError(f'max_total ({max_total}) меньше min_idle ({min_idle})')
        self._factory = factory
        self._destructor = destructor
        self._min_idle = min_idle
        self._max_idle = max_idle
        self._hysteresis = hysteresis
        self._max_total = max_total
        #: Монитор, не замок: при потолке `max_total` ожидающий `acquire` спит в `wait`, `release` — `pulse`.
        self._lock = Monitor(name if name is not None else f'ObjectPool@{id(self):x}', level=level,
                             floor_check=floor_check)
        #: `sanity` внутренних захватов замка пула — минимум: держатель жив (навык §3).
        self._own_sanity = holders_alive_sanity(self._lock)
        self._idle = collections.deque()
        self._issued = {}           # id(объект) → объект (держим ссылку, чтобы id не переиспользовался)
        self._created = 0
        self._destroyed = 0
        for _ in range(min_idle):
            self._idle.append(self._make())

    @property
    def name(self):
        return self._lock.name

    @property
    def holders_alive(self):
        """Минимальный `sanity` для `acquire` у владельца, которому нечего проверять кроме живости держателей замка пула."""
        return self._own_sanity

    def _make(self):
        self._created += 1
        return self._factory()

    def _destroy(self, obj):
        self._destroyed += 1
        if self._destructor is not None:
            self._destructor(obj)

    def _total(self):
        return len(self._idle) + len(self._issued)

    def _top_up(self):
        if len(self._idle) < self._min_idle - self._hysteresis:
            while len(self._idle) < self._min_idle and (self._max_total is None or self._total() < self._max_total):
                self._idle.append(self._make())

    def acquire(self, sanity, quantum=None):
        """Свободный объект или новый от фабрики; при потолке `max_total` — ожидание `release` по Правилу 3."""
        validate_sanity(sanity)
        with self._lock.held(sanity, quantum):
            while not self._idle and self._max_total is not None and self._total() >= self._max_total:
                self._lock.wait(sanity, quantum)
            if self._idle:
                obj = self._idle.popleft()
            else:
                obj = self._make()
            self._issued[id(obj)] = obj
            self._top_up()
            return obj

    def release(self, obj):
        """Вернуть объект в свободные; чужой объект — ошибка; лишние сверх порога — деструктору."""
        with self._lock.held(self._own_sanity):
            if self._issued.pop(id(obj), None) is None:
                raise ValueError(f'release в пул «{self.name}» объекта, который пул не выдавал: {obj!r}')
            self._idle.append(obj)
            if len(self._idle) > self._max_idle + self._hysteresis:
                while len(self._idle) > self._max_idle:
                    self._destroy(self._idle.pop())
            if self._max_total is not None:
                self._lock.pulse()

    def idle_count(self):
        with self._lock.held(self._own_sanity):
            return len(self._idle)

    def issued_count(self):
        with self._lock.held(self._own_sanity):
            return len(self._issued)

    def debug_snapshot(self):
        snapshot = self._lock.debug_snapshot()
        snapshot.update(idle=len(self._idle), issued=len(self._issued), created=self._created,
                        destroyed=self._destroyed, min_idle=self._min_idle, max_idle=self._max_idle,
                        hysteresis=self._hysteresis, max_total=self._max_total)
        return snapshot
