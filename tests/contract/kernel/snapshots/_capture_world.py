# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Мир для стендов снятия: агентные активности с лентами, тул-активности с телами, три модуля со состоянием, поток
мутаций (ТЗ 1.15 §2.4, §3 «1.15б» п.13). Один дом для двух стендов — замера производительности
(`tests/soak/kernel/snapshots/test_capture_perf.py`, медленный слой, пороги) и короткого функционального «журнал не
копится» (`tests/stand/snapshots/test_journal_stand.py`, быстрый слой, без порогов): мир строится одинаково, различается
только размер и то, что на нём измеряют.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio
import sys

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_SEMILOCAL
from tests.contract.kernel.block_manager._support import payload
from tests.contract.kernel.snapshots._support import SnapshotsAsyncContractCase, as_module
from tests.contract.kernel.structural_serialization._support import _StructuralMixin

__all__ = ('CaptureWorldCase', 'BATCH', 'BODY')

#: Сообщений в одной операции наполнения ленты — чтобы наполнение не поднимало сторож долгого удержания замка.
BATCH = 10
#: Тело тул-активности, байты: горячий бинарный чанк.
BODY = payload(5000, seed=19)


class CaptureWorldCase(_StructuralMixin, SnapshotsAsyncContractCase):
    async def build_capture_world(self, kernel, agents, messages, tools):
        """Мир стенда: `agents` агентов по `messages` сообщений, `tools` тул-активностей с телом. Возвращает
        `(идентификаторы агентов, идентификатор корневой)`."""
        self.load(kernel, 'stateful')
        sys.modules['modules.snap_slow.main'].HOLD = 0.0        # стенду нужен чистый замер: без искусственной задержки
        sys.modules['modules.snap_broken.main'].BROKEN = False  # и без шума оповещений о падении
        room_id, root_id = self.room(kernel)
        agent_ids = [self.agent(kernel, room_id) for _ in range(agents)]
        with as_module('builder'):
            for agent_id in agent_ids:
                for start in range(0, messages, BATCH):      # пачками: одна операция на всю ленту держит замок
                    pairs = tuple((agent_id, Message((TextChunk(f'сообщение {i} ' * 4),)))  # дольше порога сторожа
                                  for i in range(start, min(start + BATCH, messages)))
                    kernel.activities.kernel_add_multi_messages_atomic(pairs)
        tool_ids = [self.launch(kernel, root_id, 'snap_hold') for _ in range(tools)]
        self.assertTrue(await self.wait_for(lambda: len(kernel.tools.kernel_get_running_tools_atomic()) >= tools))
        for tool_id in tool_ids:
            with as_module('builder'):
                kernel.activities.kernel_add_message_atomic(
                    tool_id, Message((self.hot_chunk(kernel, BODY, extension='bin'),)))
        return agent_ids, root_id

    @staticmethod
    def mutate_once(kernel, agent_ids, index):
        """Одна мутация мира: сообщение в ленту агента по кругу, на каждой седьмой ещё и метка в мете активности."""
        agent_id = agent_ids[index % len(agent_ids)]
        with as_module('mutator'):
            kernel.activities.kernel_add_message_atomic(agent_id, Message((TextChunk(f'шум {index}'),)))
            if index % 7 == 0:
                kernel.activities.kernel_get_activity_meta_atomic(agent_id).set(AREA_SEMILOCAL, 'tick', index)

    async def mutator(self, kernel, agent_ids, stop, counter):
        """Мутатор до остановки: мутация, затем уступка циклу (`sleep(0.002)` — отдача, а не ожидание условия)."""
        index = 0
        while not stop.is_set():
            self.mutate_once(kernel, agent_ids, index)
            counter[0] += 1
            index += 1
            await asyncio.sleep(0.002)
