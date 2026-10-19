# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Рассылка с ожиданием записи соседям (ТЗ 2.6, приложение 06b §2.3): ручка завершения волны и отчёт.

Ручка — один объект на волну: счётчик каналов (`Atomic`), исходы по именам каналов и событие «все отметились»
(`AsyncManualResetEvent`, взводится из потока писателя через `set_from_thread(loop)`). Писатель канала после записи
или ошибки отмечает свой канал; закрытие канала отмечает его невыписанные единицы «не удалось». Ждущий (дверь
`kernel_broadcast_async`) ждёт событие квантами на реальных часах и собирает отчёт: `handed` — байты записаны в
пайп соседа, `failed` — запись не удалась или канал закрыт, `timed_out` — к сроку не отметились (запись из очереди
не снята: писатель допишет). Ручка создаётся только когда есть кто ждёт, и уходит вместе с ним — реестра тикетов нет.

Двери рассылки ведут в акты потоков каналов — `BROADCAST_DOOR_ACTS` (§2.2): обе двери проверяют их по ограничению
вызвавшего до постановки первого байта.
"""
import dataclasses

from kernel.acts import names as act_names
from sync.async_floor import AsyncManualResetEvent
from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentDict

#: Акты, которыми потоки писателей каналов пишут волну: пайпы детей и канал вверх. Проверяются оба имени всегда:
#: тул без флага внешнего взаимодействия не должен зависеть от того, есть ли сейчас канал вверх.
BROADCAST_DOOR_ACTS = (act_names.STDIO_WRITE_SYNC_ACT_NAME, act_names.ENVIRONMENT_WRITE_ACT_NAME)
#: Исходы канала в ручке.
HANDED = 'handed'
FAILED = 'failed'


@dataclasses.dataclass(frozen=True, slots=True)
class BroadcastReport:
    """Чего дождались: только то, что честно знает процесс — запись соседям, не доставка адресатам."""

    wave_id: bytes
    handed: tuple                      # имена каналов, куда байты записаны
    failed: tuple                      # пары (имя канала, причина): запись не удалась или канал закрыт
    timed_out: tuple                   # имена каналов, не отметившихся к сроку (писатель допишет)

    @property
    def complete(self):
        """Все соседи получили байты."""
        return not self.failed and not self.timed_out


class BroadcastHandle:
    """Ручка завершения одной волны: отметки каналов из потоков писателей, событие для ждущего в цикле."""

    __slots__ = ('wave_id', '_loop', '_names', '_remaining', '_outcomes', '_done')

    def __init__(self, wave_id, loop, names):
        self.wave_id = wave_id
        self._loop = loop
        self._names = tuple(names)
        self._remaining = Atomic(len(self._names))
        self._outcomes = ConcurrentDict(f'channels.broadcast.{wave_id.hex()[:8]}')
        self._done = AsyncManualResetEvent(f'channels.broadcast_done.{wave_id.hex()[:8]}')

    def mark(self, name, outcome, reason=None):
        """Отметить канал `name` (из любого потока): `HANDED` или `FAILED` с причиной; последняя отметка взводит
        событие. Повторная отметка одного канала невозможна по построению: единица очереди достаётся один раз."""
        self._outcomes.set(name, (outcome, reason))
        if self._remaining.decrement() == 1:
            self._done.set_from_thread(self._loop)

    async def try_wait_for(self, timeout):
        return await self._done.try_wait_for(timeout)

    def is_done(self):
        return self._done.is_set()

    def report(self):
        """Отчёт по текущим отметкам: не отметившиеся — `timed_out`."""
        handed, failed, pending = [], [], []
        for name in self._names:
            found, entry = self._outcomes.try_get(name)
            if not found:
                pending.append(name)
            elif entry[0] == HANDED:
                handed.append(name)
            else:
                failed.append((name, entry[1]))
        return BroadcastReport(self.wave_id, tuple(handed), tuple(failed), tuple(pending))
