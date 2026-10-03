# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11в §2.3, §4 п.1–2: функция задачи едет путём; что не может быть задачей — отказ при создании задачи;
задачи и ответы — виды структурного слоя, аргументы с чанками укладываются штатным обходом."""
import types

from kernel.entities.chunks import TextChunk
from kernel.serialization.structural import (DetachedUnpackContext, KernelUnpackContext, RECIPIENT_PROCESS_WITH_KERNEL,
                                             RECIPIENT_PROCESS_WITHOUT_KERNEL, UnsupportedValueError)
from kernel.transport import NativeTransportProtocol
from kernel.workers import CallTask, ExitTask, RemoteCallableError, TaskFailure, TaskResult
from tests.contract.kernel.structural_serialization._support import modes
from tests.contract.kernel.worker_pool import samples
from tests.contract.kernel.worker_pool._support import SAMPLES, WorkerCase


class CallableTest(WorkerCase):
    def test_module_function_static_and_class_methods_are_accepted(self):
        for fn, qualname in ((samples.add, 'add'), (samples.async_mul, 'async_mul'),
                             (samples.Holder.static_add, 'Holder.static_add'),
                             (samples.Holder.class_name, 'Holder.class_name')):
            task = CallTask.from_callable(fn, (1, 2) if 'add' in qualname or 'mul' in qualname else ())
            self.assertEqual((task.module, task.qualname), (SAMPLES, qualname))

    def test_what_cannot_travel_by_path_is_refused(self):
        main_copy = types.FunctionType(samples.add.__code__, samples.add.__globals__, 'add')
        main_copy.__module__ = '__main__'
        twin = types.FunctionType(samples.add.__code__, samples.add.__globals__, 'add')
        twin.__module__ = samples.add.__module__
        twin.__qualname__ = samples.add.__qualname__
        refused = {
            'лямбда': lambda: 1,
            'вложенная': samples.make_nested(),
            'обёрнута без сохранения имени': samples.decorated_without_wraps,
            'из __main__': main_copy,
            'путь ведёт к другой функции': twin,
            'метод экземпляра': samples.Holder().bound,
            'не функция': 42,
        }
        for label, fn in refused.items():
            with self.subTest(label):
                with self.assertRaises(RemoteCallableError):
                    CallTask.from_callable(fn)

    def test_arguments_must_be_a_tuple_and_a_dict(self):
        with self.assertRaises(TypeError):
            CallTask.from_callable(samples.add, [1, 2])
        with self.assertRaises(TypeError):
            CallTask.from_callable(samples.add, (1, 2), [('b', 2)])


class TaskKindsTest(WorkerCase):
    def _round_trip(self, kernel, value, *, to_worker=True):
        """Уложить как едет по каналу и восстановить как увидит другая сторона."""
        if to_worker:
            protocol = NativeTransportProtocol(pack_modes=modes(recipient=RECIPIENT_PROCESS_WITHOUT_KERNEL),
                                               unpack_context=DetachedUnpackContext(), kernel=kernel)
        else:
            protocol = NativeTransportProtocol(pack_modes=modes(recipient=RECIPIENT_PROCESS_WITH_KERNEL),
                                               unpack_context=KernelUnpackContext(kernel), kernel=kernel)
        data, _hold = protocol.encode_object(value)
        units = protocol.decoder().feed(data)
        self.assertEqual(len(units), 1)
        return units[0].value

    def test_call_task_with_chunks_in_arguments(self):
        kernel = self.make_transport_kernel()
        chunk = TextChunk('аргумент-чанк')
        task = CallTask.from_callable(samples.echo, ({'chunk': chunk, 'n': (1, 2)},), {'flag': True})
        back = self._round_trip(kernel, task)
        self.assertIsInstance(back, CallTask)
        self.assertEqual((back.module, back.qualname), (SAMPLES, 'echo'))
        self.assertEqual(back.args[0]['n'], (1, 2))
        self.assertEqual(back.args[0]['chunk'].text, 'аргумент-чанк')
        self.assertEqual(back.kwargs, {'flag': True})

    def test_exit_result_and_failure(self):
        kernel = self.make_transport_kernel()
        self.assertIsInstance(self._round_trip(kernel, ExitTask()), ExitTask)
        result = self._round_trip(kernel, TaskResult({'k': [1, 'два']}), to_worker=False)
        self.assertIsInstance(result, TaskResult)
        self.assertEqual(result.value, {'k': [1, 'два']})
        failure = self._round_trip(kernel, TaskFailure('ValueError', 'текст', 'трасса'), to_worker=False)
        self.assertIsInstance(failure, TaskFailure)
        self.assertEqual((failure.type_name, failure.text, failure.traceback_text), ('ValueError', 'текст', 'трасса'))

    def test_unregistered_object_in_arguments_is_refused_with_place(self):
        kernel = self.make_transport_kernel()
        task = CallTask.from_callable(samples.echo, ([object()],))
        with self.assertRaises(UnsupportedValueError) as caught:
            self._round_trip(kernel, task)
        self.assertIn('object', str(caught.exception))
