# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд производительности снятия (ТЗ 1.15 §2.4, §3 1.15б п.13): 100 агентных активностей с лентами по 200
сообщений, 20 инструментальных с телами, три дамми-модуля с `get_p_state`; поток мутаций из нескольких задач; два
контекста (с телами и без); P-кадры с частотой 2 Гц в течение `DURATION` секунд без накопления журнала. Замер —
время под замком на один P-кадр (`Frame.lock_seconds`: монотонные часы вокруг атомарной фазы) и укладка вне замка.

Порог под замком (записка §5.3): медиана ≤ 10 мс и 95-й процентиль ≤ 30 мс. Физика: атомарная фаза P — чтение
журнала от курсора, схлопывание и снимки затронутых сообщений — около 15 мкс на запись журнала при штатном режиме
примитивов (`debug=minimal`: каждый захват замка коллекции ведёт учёт иерархии), то есть 3–4 мс на 250 записей за
полсекунды; опрос трёх модулей и двадцати тул-активностей — доли миллисекунды; остальное до порога — сборщик мусора
на мире в сотню тысяч объектов и вытеснение потока на загруженной машине CI (процентиль — тот же запас). Полный кадр
на этой нагрузке — длительность печатается в отчёт прогона, порога нет (ТЗ §1 п.15)."""
import asyncio
import sys
import time

from kernel.entities.message import Message
from kernel.entities.chunks import TextChunk
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.snapshots import BODIES_EMBED, BODIES_SKIP, FRAME_I, FRAME_P
from tests.contract.kernel.block_manager._support import payload
from tests.contract.kernel.snapshots._support import SnapshotsAsyncContractCase, as_module, module_state
from tests.contract.kernel.structural_serialization._support import _StructuralMixin

AGENTS = 100
MESSAGES = 200
#: Сообщений в одной операции наполнения ленты — чтобы наполнение не поднимало сторож долгого удержания замка.
BATCH = 10
TOOLS = 20
#: Длительность потока P-кадров, секунды, и частота.
DURATION = 30.0
RATE = 2.0
MEDIAN_LIMIT = 0.010
P95_LIMIT = 0.030
BODY = payload(5000, seed=19)


class CaptureStandTest(_StructuralMixin, SnapshotsAsyncContractCase):
    async def _mutator(self, kernel, agents, stop, counter):
        index = 0
        while not stop.is_set():
            agent_id = agents[index % len(agents)]
            with as_module('mutator'):
                kernel.activities.kernel_add_message_atomic(agent_id, Message((TextChunk(f'шум {index}'),)))
                if index % 7 == 0:
                    kernel.activities.kernel_get_activity_meta_atomic(agent_id).set(AREA_SEMILOCAL, 'tick', index)
            counter[0] += 1
            index += 1
            await asyncio.sleep(0.002)

    async def test_two_contexts_at_two_hertz_keep_the_lock_phase_within_the_threshold(self):
        kernel = self.make_snapshot_kernel()
        self.load(kernel, 'stateful')
        sys.modules['modules.snap_slow.main'].HOLD = 0.0        # стенду нужен чистый замер: без искусственной задержки
        sys.modules['modules.snap_broken.main'].BROKEN = False  # и без шума оповещений о падении
        room_id, root_id = self.room(kernel)
        agents = [self.agent(kernel, room_id) for _ in range(AGENTS)]
        with as_module('builder'):
            for agent_id in agents:
                for start in range(0, MESSAGES, BATCH):      # пачками: одна операция на 200 сообщений держит замок
                    pairs = tuple((agent_id, Message((TextChunk(f'сообщение {i} ' * 4),)))  # дольше порога сторожа
                                  for i in range(start, start + BATCH))
                    kernel.activities.kernel_add_multi_messages_atomic(pairs)
        tools = [self.launch(kernel, root_id, 'snap_hold') for _ in range(TOOLS)]
        self.assertTrue(await self.wait_for(lambda: len(kernel.tools.kernel_get_running_tools_atomic()) >= TOOLS))
        for tool_id in tools:
            with as_module('builder'):
                kernel.activities.kernel_add_message_atomic(
                    tool_id, Message((self.hot_chunk(kernel, BODY, extension='bin'),)))
        with_bodies = self.context(kernel, bodies=BODIES_EMBED)
        without = self.context(kernel, bodies=BODIES_SKIP)
        started = time.monotonic()
        first = with_bodies.capture_frame()
        full_seconds = time.monotonic() - started
        self.assertEqual(first.kind, FRAME_I)
        first.release()
        without.capture_frame().release()                   # у контекста без тел все тела отложены — скоупы закрыть
        state = module_state('snap_counter')
        stop = asyncio.Event()
        counter = [0]
        mutators = [asyncio.ensure_future(self._mutator(kernel, agents, stop, counter)) for _ in range(4)]
        locks, packs = [], []
        try:
            deadline = time.monotonic() + DURATION
            next_tick = time.monotonic()
            tick = 0
            while time.monotonic() < deadline:
                tick += 1
                next_tick += 1.0 / RATE                      # ритм по часам, не «сон после работы»
                state.COUNT = tick
                state.TOOL_P_VALUE = {'tick': tick} if tick % 3 == 0 else None
                for context in (with_bodies, without):
                    frame = await context.try_capture_p_frame_async()
                    self.assertEqual(frame.kind, FRAME_P)
                    locks.append(frame.lock_seconds)
                    packs.append(frame.pack_seconds)
                    frame.release()
                self.assertLessEqual(kernel.snapshots.journal_state().entries, 1000, 'курсоры догоняют: журнал не копится')
                await asyncio.sleep(max(0.0, next_tick - time.monotonic()))
        finally:
            stop.set()
            for task in mutators:
                task.cancel()
            await asyncio.gather(*mutators, return_exceptions=True)
        locks.sort()
        median = locks[len(locks) // 2]
        p95 = locks[int(len(locks) * 0.95)]
        print(f'\n[stand snapshots] I-кадр {AGENTS}×{MESSAGES} + {TOOLS} тел: {full_seconds * 1000:.1f} мс, '
              f'{len(first.bytes) / 1024:.0f} КиБ; P-кадров {len(locks)} за {DURATION:.0f} с, мутаций {counter[0]}; '
              f'под замком: медиана {median * 1000:.2f} мс, p95 {p95 * 1000:.2f} мс, max {locks[-1] * 1000:.2f} мс; '
              f'укладка: max {max(packs) * 1000:.2f} мс', file=sys.stderr)
        self.assertLessEqual(median, MEDIAN_LIMIT, f'медиана под замком {median * 1000:.2f} мс')
        self.assertLessEqual(p95, P95_LIMIT, f'p95 под замком {p95 * 1000:.2f} мс')
        self.assertGreaterEqual(len(locks), int(DURATION * RATE) * 2 - 4)
        # Сторож долгого удержания замка и замер функций состояния меряют стенные часы: на куче в сотню тысяч объектов
        # сборка мусора второго поколения останавливает поток на десятки и сотни миллисекунд (замер под `gc.callbacks`:
        # 15 сборок за 40 с, паузы 24–633 мс), и пауза посреди любой операции — наполнения лент, кадра, микросекундной
        # функции состояния тула — даёт законное предупреждение, не относящееся к снятию: его стенд меряет сам,
        # медианой и процентилем выше, а порог функций состояния проверяют contract-тесты.
        self.assert_no_warnings(kernel, allowed=('kernel.lock.long_hold', 'snapshots.slow_module_state'))
