# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11г §1 п.15, §2.2: удалённые объекты воркера — создать по пути, методы, свойства, освобождение, ссылки в
аргументах задачи, итерация, очистка таблицы; в процессном и внутрипроцессном режимах одна семантика."""
import os

from kernel.workers import (MODE_IN_PROCESS, MODE_PROCESS, CallablePath, ObjectsCleared, RemoteCallableError, RemoteObjectError,
                            RemoteObjectRef, RemoteTaskError, RemoteTaskTimeoutError)
from tests._support import world
from tests.contract.kernel.worker_pool import objects
from tests.contract.kernel.worker_pool._support import WorkerAsyncCase, within


class _ObjectsContract:
    MODE = None

    def make(self):
        kernel = self.make_worker_kernel()
        return kernel, self.worker(kernel, mode=self.MODE)

    async def test_create_call_get_set_release(self):
        _kernel, worker = self.make()
        ref = await within(worker.create_async(objects.Counter, (10,)))
        self.assertIsInstance(ref, RemoteObjectRef)
        self.assertEqual(await within(worker.call_async(ref, 'add', (5,))), 15)
        self.assertEqual(await within(worker.call_async(ref, 'add', kwargs={'step': 1})), 16)
        self.assertEqual(await within(worker.call_async(ref, 'add_async', (4,))), 20, 'асинхронный метод дожидается')
        self.assertEqual(await within(worker.get_async(ref, 'value')), 20)
        await within(worker.set_async(ref, 'value', 100))
        self.assertEqual(await within(worker.call_async(ref, 'add')), 101)
        self.assertEqual(worker.unreleased_count(), 1)
        await within(worker.release_async(ref))
        self.assertEqual(worker.unreleased_count(), 0)
        with self.assertRaises(RemoteTaskError) as caught:
            await within(worker.call_async(ref, 'add'))
        self.assertEqual(caught.exception.type_name, 'RemoteObjectError', 'освобождённый объект в воркере неизвестен')

    async def test_objects_as_top_level_arguments(self):
        _kernel, worker = self.make()
        first = await within(worker.create_async(objects.Counter, (2,)))
        second = await within(worker.create_async(objects.Counter, (3,)))
        self.assertEqual(await within(worker.run_async(objects.sum_counters, (first, second))), 5,
                         'задача над двумя объектами: ссылки превращаются в живые объекты')
        self.assertEqual(await within(worker.run_async(objects.counter_type, kwargs={'obj': first})), 'Counter')

    async def test_nested_reference_is_refused_at_the_host(self):
        _kernel, worker = self.make()
        ref = await within(worker.create_async(objects.Counter))
        with self.assertRaises(RemoteObjectError):
            await within(worker.run_async(objects.counter_type, ([ref],)))
        with self.assertRaises(RemoteObjectError):
            await within(worker.run_async(objects.counter_type, ({'obj': ref},)))

    async def test_reference_of_another_worker_is_refused(self):
        kernel, worker = self.make()
        other = self.worker(kernel, mode=self.MODE, name='other')
        ref = await within(other.create_async(objects.Counter))
        with self.assertRaises(RemoteObjectError):
            await within(worker.call_async(ref, 'add'))
        with self.assertRaises(RemoteObjectError):
            await within(worker.run_async(objects.counter_type, (ref,)))

    async def test_iteration_of_sync_and_async_generators(self):
        _kernel, worker = self.make()
        for factory in (objects.numbers, objects.numbers_async):
            ref = await within(worker.create_async(factory, (3,)))
            seen = []
            while True:
                has, value = await within(worker.next_async(ref))
                if not has:
                    break
                seen.append(value)
            self.assertEqual(seen, [0, 1, 2], factory.__name__)
            await within(worker.release_async(ref))

    async def test_clear_reports_deleted_and_leaked(self):
        _kernel, worker = self.make()
        await within(worker.create_async(objects.Counter))
        await within(worker.create_async(objects.Counter))
        await within(worker.create_async(objects.Leaky))
        report = await within(worker.clear_objects_async())
        self.assertIsInstance(report, ObjectsCleared)
        self.assertEqual((report.deleted, report.failed), (2, 1), 'утёкший объект — «не удалось»')
        self.assertEqual(worker.unreleased_count(), 0)

    async def test_class_path_rules(self):
        _kernel, worker = self.make()
        with self.assertRaises(RemoteCallableError):
            await within(worker.create_async(objects.make_local_class()))
        with self.assertRaises(RemoteCallableError):
            await within(worker.create_async(lambda: None))


class ProcessObjectsTest(_ObjectsContract, WorkerAsyncCase):
    MODE = MODE_PROCESS

    async def test_objects_live_in_the_worker_process(self):
        _kernel, worker = self.make()
        ref = await within(worker.create_async(objects.Counter))
        self.assertNotEqual(await within(worker.call_async(ref, 'pid')), world.getpid())

    async def test_first_item_arrives_before_the_generator_ends(self):
        _kernel, worker = self.make()
        with world.TemporaryDirectory() as folder:
            witness = os.path.join(folder, 'witness')
            ref = await within(worker.create_async(objects.endless_with_witness, (witness,)))
            self.assertEqual(await within(worker.next_async(ref)), (True, 'первый'))
            with self.assertRaises(RemoteTaskTimeoutError):
                await within(worker.next_async(ref, timeout=0.5))


class InProcessObjectsTest(_ObjectsContract, WorkerAsyncCase):
    MODE = MODE_IN_PROCESS

    async def test_objects_live_in_this_process(self):
        _kernel, worker = self.make()
        ref = await within(worker.create_async(objects.Counter))
        self.assertEqual(await within(worker.call_async(ref, 'pid')), world.getpid())


class CallablePathTest(WorkerAsyncCase):
    """ТЗ 1.11г §2.4 (записка §4.2): путь к вызываемому без импорта у хоста — для кода внешней среды, который процесс
    системы импортировать не может: вместо функции в задаче и создании объекта, и аргументом верхнего уровня."""

    async def test_path_instead_of_function_and_class(self):
        kernel = self.make_worker_kernel()
        worker = self.worker(kernel)
        module = 'tests.contract.kernel.worker_pool.objects'
        ref = await within(worker.create_async(CallablePath(module, 'Counter'), (7,)))
        self.assertEqual(await within(worker.call_async(ref, 'add')), 8)
        self.assertEqual(await within(worker.run_async(CallablePath(module, 'sum_counters'), (ref, ref))), 16)

    async def test_path_as_top_level_argument_becomes_the_callable(self):
        kernel = self.make_worker_kernel()
        worker = self.worker(kernel)
        path = CallablePath('tests.contract.kernel.worker_pool.objects', 'Counter')
        self.assertEqual(await within(worker.run_async(objects.instantiate_name, (path,))), 'Counter')

    async def test_wrong_path_fails_in_the_worker(self):
        kernel = self.make_worker_kernel()
        worker = self.worker(kernel)
        with self.assertRaises(RemoteTaskError):
            await within(worker.run_async(CallablePath('tests.contract.kernel.worker_pool.objects', 'Ghost')))
        with self.assertRaises(TypeError):
            CallablePath('', 'X')
