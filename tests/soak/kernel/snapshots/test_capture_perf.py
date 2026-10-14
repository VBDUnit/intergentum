# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Замер производительности снятия (ТЗ 1.15 §2.4, §3 1.15б п.13; ТЗ 1.15ж, пакет 5.4, вердикт 9.3) — только под
`--slow`: 100 агентных активностей с лентами по 200 сообщений, 20 инструментальных с телами, три дамми-модуля с
`get_p_state`; поток мутаций из нескольких задач; два контекста (с телами и без); P-кадры с частотой 2 Гц в течение
`DURATION` секунд. Замер — время под замком на один P-кадр (`Frame.lock_seconds`: монотонные часы вокруг атомарной
фазы) и укладка вне замка.

Пороги в миллисекундах — измерение на общей машине, то есть шум нагрузки соседних процессов, а не поведение: в быстром
слое их держать нельзя (прогон «по доработке» не должен ждать полминуты ради числа, которое плавает). Поведение
«журнал не копится при работающих курсорах» проверяет короткий функциональный стенд без порогов:
`tests/stand/snapshots/test_journal_stand.py` (быстрый слой).

Порог под замком (записка §5.3): медиана ≤ 10 мс и 95-й процентиль ≤ 30 мс. Физика: атомарная фаза P — чтение
журнала от курсора, схлопывание и снимки затронутых сообщений — около 15 мкс на запись журнала при штатном режиме
примитивов (`debug=minimal`: каждый захват замка коллекции ведёт учёт иерархии), то есть 3–4 мс на 250 записей за
полсекунды; опрос трёх модулей и двадцати тул-активностей — доли миллисекунды; остальное до порога — сборщик мусора
на мире в сотню тысяч объектов и вытеснение потока на загруженной машине CI (процентиль — тот же запас). Полный кадр
на этой нагрузке — длительность печатается в отчёт прогона, порога нет (ТЗ §1 п.15)."""
import asyncio

from kernel.snapshots import BODIES_EMBED, BODIES_SKIP, FRAME_I, FRAME_P
from tests._support import world
from tests.contract.kernel.snapshots._capture_world import CaptureWorldCase
from tests.contract.kernel.snapshots._support import module_state

AGENTS = 100
MESSAGES = 200
TOOLS = 20
#: Длительность потока P-кадров, секунды, и частота.
DURATION = 30.0
RATE = 2.0
MEDIAN_LIMIT = 0.010
P95_LIMIT = 0.030


class CapturePerfTest(CaptureWorldCase):
    async def test_two_contexts_at_two_hertz_keep_the_lock_phase_within_the_threshold(self):
        kernel = self.make_snapshot_kernel()
        agents, _root_id = await self.build_capture_world(kernel, AGENTS, MESSAGES, TOOLS)
        with_bodies = self.context(kernel, bodies=BODIES_EMBED)
        without = self.context(kernel, bodies=BODIES_SKIP)
        started = world.monotonic()
        first = with_bodies.capture_frame()
        full_seconds = world.monotonic() - started
        self.assertEqual(first.kind, FRAME_I)
        first.release()
        without.capture_frame().release()                   # у контекста без тел все тела отложены — скоупы закрыть
        state = module_state('snap_counter')
        stop = asyncio.Event()
        counter = [0]
        mutators = [asyncio.ensure_future(self.mutator(kernel, agents, stop, counter)) for _ in range(4)]
        locks, packs = [], []
        try:
            deadline = world.monotonic() + DURATION
            next_tick = world.monotonic()
            tick = 0
            while world.monotonic() < deadline:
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
                await asyncio.sleep(max(0.0, next_tick - world.monotonic()))
        finally:
            stop.set()
            for task in mutators:
                task.cancel()
            await asyncio.gather(*mutators, return_exceptions=True)
        locks.sort()
        median = locks[len(locks) // 2]
        p95 = locks[int(len(locks) * 0.95)]
        print(f'\n[soak snapshots] I-кадр {AGENTS}×{MESSAGES} + {TOOLS} тел: {full_seconds * 1000:.1f} мс, '
              f'{len(first.bytes) / 1024:.0f} КиБ; P-кадров {len(locks)} за {DURATION:.0f} с, мутаций {counter[0]}; '
              f'под замком: медиана {median * 1000:.2f} мс, p95 {p95 * 1000:.2f} мс, max {locks[-1] * 1000:.2f} мс; '
              f'укладка: max {max(packs) * 1000:.2f} мс')
        self.assertLessEqual(median, MEDIAN_LIMIT, f'медиана под замком {median * 1000:.2f} мс')
        self.assertLessEqual(p95, P95_LIMIT, f'p95 под замком {p95 * 1000:.2f} мс')
        self.assertGreaterEqual(len(locks), int(DURATION * RATE) * 2 - 4)
        # Сторож долгого удержания замка и замер функций состояния меряют стенные часы: на куче в сотню тысяч объектов
        # сборка мусора второго поколения останавливает поток на десятки и сотни миллисекунд (замер под `gc.callbacks`:
        # 15 сборок за 40 с, паузы 24–633 мс), и пауза посреди любой операции — наполнения лент, кадра, микросекундной
        # функции состояния тула — даёт законное предупреждение, не относящееся к снятию: его стенд меряет сам,
        # медианой и процентилем выше, а порог функций состояния проверяют contract-тесты.
        self.assert_no_warnings(kernel, allowed=('kernel.lock.long_hold', 'snapshots.slow_module_state'))
