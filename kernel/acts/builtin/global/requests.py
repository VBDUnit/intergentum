# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Заявки корню на куски памяти: транспорт заявки — за интерфейсом (вердикт архитектора, вопрос 6 отчёта 1.8).

Сегменты выделяет только корень; ребёнку, которому не хватило места, нужно ПОПРОСИТЬ. Канон задумывает просьбу
рассылкой (`kernel_broadcast_atomic`, арх 040 §5а), но рассылки до захода 1.14 нет. Поэтому:

- `RootRequestTransport` — интерфейс «как заявка доезжает до корня»: у просителя `request_refill()` /
  `request_fat(need)`, у корня `pending_refill()` / `pending_fat()`;
- `SharedMailboxTransport` — **ВРЕМЕННОЕ РЕШЕНИЕ** (до захода 1.14): почтовый ящик в управляющем сегменте
  (счётчик заявок на пополнение, слоты заявок на толстые куски); фон корня читает его раз в период.
  ТЗ 1.14: заменить на транспорт поверх рассылки — новый класс с тем же интерфейсом, пул не меняется.

Ответы корня транспорту не принадлежат: флаг «исчерпан» с номером обслуженной заявки и доска ответов по толстым
кускам (статус «готово/отказано» + номер куска) лежат в управляющем сегменте при любом транспорте — ребёнок видит
их физикой общей памяти, возить ответ рассылкой не нужно.
"""
import dataclasses

from .layout import (F_PID, F_SIZE, F_STATUS, F_TOKEN, FAT_REQUESTED, FAT_SLOT, FAT_SLOTS, H_REFILL_REQUESTS,
                     I64, U64)


@dataclasses.dataclass(frozen=True, slots=True)
class FatRequest:
    """Заявка на толстый кусок: кто просит (pid + жетон старта), сколько байт нагрузки, где ответить (слот доски)."""

    pid: int
    token: int
    size: int
    slot: int


class RootRequestTransport:
    """Интерфейс доставки заявок корню. Все методы — под замком пула (его берёт вызывающий пул)."""

    def request_refill(self):
        """Проситель: заявка «нужен свободный обычный кусок» → номер заявки (для сверки ответа)."""
        raise NotImplementedError

    def request_fat(self, pid, token, need):
        """Проситель: заявка на толстый кусок под нагрузку `need` → слот доски ответов."""
        raise NotImplementedError

    def pending_refill(self):
        """Корень: номер последней поступившей заявки на пополнение (0 — не было)."""
        raise NotImplementedError

    def pending_fat(self):
        """Корень: поступившие и ещё не взятые в работу заявки на толстые куски — `(FatRequest, …)`."""
        raise NotImplementedError


class SharedMailboxTransport(RootRequestTransport):
    """ВРЕМЕННОЕ РЕШЕНИЕ до захода 1.14 (рассылка): почтовый ящик в управляющем сегменте.

    Пополнение — счётчик заявок в шапке; толстые — слот доски ответов со статусом «заявлено» (доска и ящик здесь —
    одна и та же память; транспорт рассылки положит заявку в слот доски на стороне корня).
    """

    def __init__(self, pool):
        self._pool = pool

    @property
    def _buf(self):
        return self._pool._buf

    def _slot_at(self, slot):
        return self._pool._layout.fat_at + slot * FAT_SLOT

    def request_refill(self):
        ticket = U64.unpack_from(self._buf, H_REFILL_REQUESTS)[0] + 1
        U64.pack_into(self._buf, H_REFILL_REQUESTS, ticket)
        return ticket

    def request_fat(self, pid, token, need):
        slot = self._pool.fat_board_slot(pid)
        at = self._slot_at(slot)
        I64.pack_into(self._buf, at + F_PID, pid)
        U64.pack_into(self._buf, at + F_TOKEN, token)
        U64.pack_into(self._buf, at + F_SIZE, need)
        U64.pack_into(self._buf, at + F_STATUS, FAT_REQUESTED)
        return slot

    def pending_refill(self):
        return U64.unpack_from(self._buf, H_REFILL_REQUESTS)[0]

    def pending_fat(self):
        out = []
        for slot in range(FAT_SLOTS):
            at = self._slot_at(slot)
            if U64.unpack_from(self._buf, at + F_STATUS)[0] == FAT_REQUESTED:
                out.append(FatRequest(I64.unpack_from(self._buf, at + F_PID)[0],
                                      U64.unpack_from(self._buf, at + F_TOKEN)[0],
                                      U64.unpack_from(self._buf, at + F_SIZE)[0], slot))
        return tuple(out)
