# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Арбитр мирового лока — чистая логика состояния корня (арх 040 §5б грант-схема; записка §1.3).

Живёт только у корневого процесса; переменные «держатель + очередь + срок протухания» меняет менеджер лока своими
атомарными операциями под `KernelLock` корня — сам арбитр замков не берёт и времени не читает: монотонные тики ему
передают числом, поэтому логика проверяется без ядра.
"""
import collections

from kernel.world_lock.model import WorldLockNestedError, WorldLockTokenError

_Request = collections.namedtuple('_Request', 'token deadline world since')


class Arbiter:
    __slots__ = ('_holder', '_holder_world', '_holder_deadline', '_granted_at', '_queue')

    def __init__(self):
        self._holder = None
        self._holder_world = None
        self._holder_deadline = 0.0
        self._granted_at = 0.0
        self._queue = collections.deque()

    @property
    def holder(self):
        return self._holder

    @property
    def queue(self):
        return tuple(item.token for item in self._queue)

    def request(self, token, deadline, world, now):
        """Запрос гранта: свободно → `True` (грант сразу); занято → в очередь, `False`; держатель просит снова →
        `WorldLockNestedError`."""
        # «Уже держишь» — по токену и по миру (WL-07): две корутины одного мира с разными токенами — вложенный захват.
        world = tuple(world) if world else None
        if (self._holder == token or any(item.token == token for item in self._queue)
                or (world is not None and (self._holder_world == world
                                           or any(item.world == world for item in self._queue)))):
            raise WorldLockNestedError('вложенный захват мирового лока: этот мир уже держит грант или ждёт его '
                                       '(арх 040 §5б: держатель один, вложенные захваты запрещены)')
        if self._holder is None:
            self._grant(token, deadline, now, world)
            return True
        self._queue.append(_Request(token, deadline, world, now))
        return False

    def release(self, token, now):
        """Освобождение держателем: вернуть токен следующего, кому выдан грант, или `None`. Чужой или протухший
        токен — `WorldLockTokenError`."""
        if self._holder != token:
            raise WorldLockTokenError('освобождение мирового лока не держателем: токен чужой, протух или уже отдан')
        self._holder = self._holder_world = None
        return self._next(now)

    def withdraw(self, token, now):
        """Отзыв запроса просителем, не дождавшимся гранта (ТЗ §1 п.30): ждущий — убран из очереди (`None`); токен,
        уже ставший держателем, — отпущен, как при `release`: вернуть следующего, кому выдан грант; незнакомый токен —
        `None` (грант мог протухнуть раньше — отзывать нечего)."""
        if self._holder == token:
            self._holder = self._holder_world = None
            return self._next(now)
        for item in self._queue:
            if item.token == token:
                self._queue.remove(item)
                break
        return None

    def expire(self, now, margin):
        """Такт протухания: держатель не освободил к «дедлайн + запас» → `(протухший, следующий)`; иначе
        `(None, None)`. Ожидание в очереди своего дедлайна не имеет: дедлайн токена — длительность операции после
        гранта (отсчёт протухания — с выдачи)."""
        if self._holder is None or now <= self._granted_at + self._holder_deadline + margin:
            return None, None
        expired = self._holder
        self._holder = self._holder_world = None
        return expired, self._next(now)

    def _next(self, now):
        if not self._queue:
            return None
        item = self._queue.popleft()
        self._grant(item.token, item.deadline, now, item.world)
        return item.token

    def _grant(self, token, deadline, now, world=None):
        self._holder = token
        self._holder_world = world
        self._holder_deadline = float(deadline)
        self._granted_at = now

    def debug_snapshot(self):
        return {'holder': self._holder, 'queue': len(self._queue), 'granted_at': self._granted_at,
                'holder_deadline': self._holder_deadline}
