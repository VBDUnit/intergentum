# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Вердикты архитектора по вопросам 1–2 отчёта 1.14: бутстрап во встроенном ядре («dll»: ядро создала чужая
программа, конфигурации запуска нет) молчит — корневую сам не создаёт, одно оповещение INFO; программа может по своей
воле «пнуть» его публичной функцией `start_root_room` — идемпотентно: первый вызов создаёт корневую, повторные
возвращают ту же, вызов с другим корнем — честная ошибка, одновременные — одна комната. Имена публичных функций — без
имени модуля (`get_root_room`, `start_root_room`): адресация — парой «модуль, функция»."""
import asyncio
import sys
import threading

from sync.tasks import spawn_task
from sync.threads import spawn_thread
from tests._support.waiting import DEADLINE
from tests.contract.sync._support import deadline_sanity
from tests.stand.bootstrap._support import BootstrapStandCase
from tests.stand.process_rooms._support import wait_until_async

#: Корень пинка: эхо-тул живёт, пока ему не скажут «стоп» — комната не умирает посреди проверки идемпотентности.
ECHO_ROOT = {'kind': 'tool', 'name': 'boot_echo'}


class EmbeddedBootstrapTest(BootstrapStandCase):
    def _embedded(self):
        """Ядро, встроенное в программу: без конфигурации запуска и без канала; модули — общий набор родителя."""
        modules, _settings = self.parent_set()
        kernel, _ = self.make_channels_kernel()
        kernel.modules.kernel_load_modules_non_atomic(modules, {})
        self.addAsyncCleanup(self._stop, kernel)
        return kernel

    async def _call(self, kernel, function, *args):
        return await kernel.modules.kernel_call_module_function_async('bootstrap', function, *args)

    async def test_embedded_kernel_bootstrap_stays_silent(self):
        kernel = self._embedded()
        self.assertTrue(await wait_until_async(lambda: self.notifications(kernel, 'bootstrap.embedded')))
        self.assertIsNone(kernel.modules.kernel_call_module_function_atomic('bootstrap', 'get_root_room'))
        self.assertFalse(self.notifications(kernel, 'bootstrap.root_create_failed'))

    async def test_public_functions_carry_no_module_name(self):
        kernel = self._embedded()
        names = {info.name for info in kernel.modules.kernel_get_module_public_functions_atomic('bootstrap')}
        self.assertEqual(names, {'get_root_room', 'start_root_room'})

    async def test_kick_creates_once_and_repeats_are_idempotent(self):
        kernel = self._embedded()
        await wait_until_async(lambda: self.notifications(kernel, 'bootstrap.embedded'))
        first = await self._call(kernel, 'start_root_room', ECHO_ROOT)
        self.assertTrue(kernel.activities.kernel_activity_exists_atomic(first))
        self.assertEqual(await self._call(kernel, 'start_root_room', ECHO_ROOT), first, 'тот же корень — та же комната')
        self.assertEqual(await self._call(kernel, 'start_root_room'), first, 'без корня — та же комната')
        self.assertEqual(kernel.modules.kernel_call_module_function_atomic('bootstrap', 'get_root_room'), first)

    async def test_kick_with_another_root_is_an_honest_error(self):
        kernel = self._embedded()
        await wait_until_async(lambda: self.notifications(kernel, 'bootstrap.embedded'))
        await self._call(kernel, 'start_root_room', ECHO_ROOT)
        with self.assertRaises(Exception) as caught:
            await self._call(kernel, 'start_root_room', {'kind': 'tool', 'name': 'boot_keeper'})
        self.assertIn('корнев', str(caught.exception))

    async def test_kicks_queued_in_one_loop_make_one_room(self):
        """Пять пинков корутинами одного цикла: они чередуются на `await`, но не идут одновременно — это проверка
        очереди ожидающих исхода первого, а не гонки; гонка из разных потоков — следующий тест."""
        kernel = self._embedded()
        await wait_until_async(lambda: self.notifications(kernel, 'bootstrap.embedded'))
        results = await asyncio.gather(*(self._call(kernel, 'start_root_room', ECHO_ROOT) for _ in range(5)))
        self.assertEqual(len(set(results)), 1)

    async def test_kicks_from_different_threads_through_a_gate_make_one_room(self):
        """Пинки уходят из пяти потоков разом: ворота (барьер) держат всех, пока не соберутся все пятеро, затем
        каждый ставит задачу пинка в цикл ядра. Право поднять корневую — атомарное (`START_CLAIM`), поэтому комната
        одна, остальные получают её идентификатор."""
        kernel = self._embedded()
        await wait_until_async(lambda: self.notifications(kernel, 'bootstrap.embedded'))
        loop = asyncio.get_running_loop()
        count = 5
        gate = threading.Barrier(count)

        def kick(index):
            gate.wait(DEADLINE)
            return spawn_task(lambda: self._call(kernel, 'start_root_room', ECHO_ROOT), name=f'kick-{index}-905', loop=loop)
        threads = [spawn_thread(lambda index=index: kick(index), sanity=deadline_sanity(), name=f'kicker-{index}-905')
                   for index in range(count)]
        handles = [await thread.result_async(deadline_sanity()) for thread in threads]
        results = [await handle.result_async(deadline_sanity()) for handle in handles]
        self.assertEqual(len(set(results)), 1, 'одна комната на пять пинков из пяти потоков')
        self.assertEqual(kernel.modules.kernel_call_module_function_atomic('bootstrap', 'get_root_room'), results[0])

    async def test_kick_with_a_missing_tool_raises_and_does_not_stop_the_host(self):
        kernel = self._embedded()
        await wait_until_async(lambda: self.notifications(kernel, 'bootstrap.embedded'))
        with self.assertRaises(Exception):
            await self._call(kernel, 'start_root_room', {'kind': 'tool', 'name': 'no_such_tool'})
        await asyncio.sleep(0.2)
        self.assertTrue(kernel.is_alive() and not kernel.is_shutting_down(),
                        'встроившая программа получает ошибку, её ядро не гасится')


class StopInitiationTest(BootstrapStandCase):
    """ТЗ 1.15ж, пакет 1.13 (N-01, B-05): остановку инициирует синхронный обработчик смерти корневой в потоке того,
    кто её снёс, — задача остановки ставится в цикл процесса из любого потока; две инициации из двух потоков — одна
    задача (право остановить — одно на процесс, атомарно)."""

    def _embedded(self):
        modules, _settings = self.parent_set()
        kernel, _ = self.make_channels_kernel()
        kernel.modules.kernel_load_modules_non_atomic(modules, {})
        self.addAsyncCleanup(self._stop, kernel)
        return kernel

    async def test_root_deleted_from_a_layer_thread_stops_the_kernel_with_code_zero(self):
        kernel = self._embedded()
        await wait_until_async(lambda: self.notifications(kernel, 'bootstrap.embedded'))
        room_id = await kernel.modules.kernel_call_module_function_async('bootstrap', 'start_root_room', ECHO_ROOT)
        handle = spawn_thread(lambda: kernel.activities.kernel_delete_room_long_atomic(room_id),
                              sanity=deadline_sanity(), name='deleter-1992')
        await handle.result_async(deadline_sanity())
        self.assertTrue(await wait_until_async(lambda: kernel.shutdown_completed.is_set(), DEADLINE),
                        'снос корневой из чужого потока — штатная остановка процесса')
        self.assertEqual(kernel.exit_code, 0)
        self.assertFalse(kernel.is_alive())

    async def test_two_initiations_from_two_threads_take_one_right_to_stop(self):
        kernel = self._embedded()
        await wait_until_async(lambda: self.notifications(kernel, 'bootstrap.embedded'))
        lifecycle = sys.modules['modules.bootstrap.handlers.lifecycle']
        barrier, outcomes = threading.Barrier(2), []

        def initiate(code):
            barrier.wait(DEADLINE)
            outcomes.append(lifecycle._shutdown(code))
        handles = [spawn_thread(lambda code=code: initiate(code), sanity=deadline_sanity(), name=f'stopper-{code}')
                   for code in (0, 9)]
        for handle in handles:
            await handle.result_async(deadline_sanity())
        self.assertEqual(sorted(outcomes), [False, True], 'право остановить взял ровно один')
        self.assertTrue(await wait_until_async(lambda: kernel.shutdown_completed.is_set(), DEADLINE))
        self.assertIn(kernel.exit_code, (0, 9))
