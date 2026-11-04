# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Жители зоны интерфейса — кеш (решение владельца 04.11: стрелки во вложенные комнаты; быстро и на 10 тысячах агентов).

Зона — комната GUI-активности и все вложенные в неё. Дверь ядра «жильцы комнаты» (`kernel_get_descendants_atomic`)
вложенную комнату отдаёт листом, внутрь не заходит; поэтому кандидаты «кому можно писать» и «с кем связать» не видели
жильцов вложенных комнат — стрелки туда не рисовались.

- **Набор** — id → вид (`agent`, `tool`, `room`), без самой GUI-активности. Полная сборка — обходом комнат зоны
  вглубь (каждая комната — один вызов двери: O(комнат × реестр)); бывает только когда набор помечен грязным: старт,
  рождение или снос комнаты, вливание снимка — редкие события.
- **Частые события — точечно.** Родился агент или тул — проверка «его комната в зоне» (подъём по цепочке комнат,
  O(глубина вложенности)) и одна запись; ушла активность — одна запись прочь. Счётчик агентов ведётся тут же.
- **Кандидаты** — кортеж id текстом, собранный один раз на версию набора: пока набор не менялся, каждый запрос
  получает тот же кортеж, без новых выделений памяти.

События ядра приходят задачами после операции: набор отстаёт от мира на такт — это подсказка интерфейсу, вызов всё
равно проверяет распознаватель."""
from kernel.activities.errors import ActivityNotFoundError
from kernel.entities.activity import AGENT, ROOM
from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentDict


class ZoneResidents:
    def __init__(self, ctx, server):
        self._ctx = ctx
        self._server = server
        self._kinds = ConcurrentDict(name='gui-zone')
        self._agents = Atomic(0)
        self._dirty = Atomic(True)
        self._version = Atomic(0)
        #: (версия, кортеж id текстом) — кандидаты, собранные для этой версии набора.
        self._cached = Atomic((-1, ()))

    # --- события ---

    def invalidate(self):
        """Комната родилась или снесена, влит снимок — пересобрать при следующем запросе."""
        self._dirty.set(True)

    def born(self, activity_id, room_id, kind):
        """Родился агент или тул: в зоне — в набор."""
        if self._dirty.get() or activity_id == self._server.activity_id or not self._server.in_zone(room_id):
            return
        found, _ = self._kinds.try_get(activity_id)
        if found:
            return
        self._kinds.set(activity_id, kind)
        if kind == AGENT:
            self._agents.increment()
        self._version.increment()

    def gone(self, activity_id):
        """Активность ушла: прочь из набора."""
        if self._dirty.get():
            return
        found, kind = self._kinds.try_remove(activity_id)
        if not found:
            return
        if kind == AGENT:
            self._agents.set(max(0, self._agents.get() - 1))
        self._version.increment()

    # --- запросы ---

    def candidates(self):
        """Кортеж id текстом всех жителей зоны (без GUI-активности); тот же объект, пока набор не менялся."""
        self._fresh()
        version = self._version.get()
        cached = self._cached.get()
        if cached[0] == version:
            return cached[1]
        ids = tuple(activity_id.value for activity_id, _kind in self._kinds.snapshot())
        self._cached.set((version, ids))
        return ids

    def ids(self):
        """Жители зоны — идентификаторы (без GUI-активности)."""
        self._fresh()
        return tuple(activity_id for activity_id, _kind in self._kinds.snapshot())

    def agents(self):
        self._fresh()
        return self._agents.get()

    # --- сборка ---

    def _fresh(self):
        if self._dirty.exchange(False):
            self._rebuild()

    def _rebuild(self):
        kinds, agents = {}, 0
        rooms = [self._server.room_id]
        while rooms:
            room = rooms.pop()
            try:
                residents = self._ctx.kernel_get_descendants_atomic(room)
            except ActivityNotFoundError:
                continue                                       # комнату снесли посреди обхода
            for activity_id in residents:
                try:
                    kind = self._ctx.kernel_get_activity_info_atomic(activity_id).kind
                except ActivityNotFoundError:
                    continue
                if kind == ROOM:
                    rooms.append(activity_id)
                if activity_id == self._server.activity_id:
                    continue
                kinds[activity_id] = kind
                agents += kind == AGENT
        self._kinds.clear()
        for activity_id, kind in kinds.items():
            self._kinds.set(activity_id, kind)
        self._agents.set(agents)
        self._version.increment()
