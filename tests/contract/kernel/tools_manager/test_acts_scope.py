# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.10 §3 п.5: флаг внешнего взаимодействия принуждается скоупом разрешённых актов менеджера актов
(концепт 044 «Флаг…»; арх 044 §3; приложение §5): акт из тула без флага отвергается до исполнения; операционщина
ядра внутри тела (метки времени) работает через антискоуп; публичная функция и задача наследуют ограничение;
синхронный обработчик другого модуля не ограничен; вложенный тул — по своему флагу."""
import contextvars

from kernel.acts.errors import ActNotAllowedError
from kernel.acts.model import ActArgument, KIND_ATOMIC, SYNC
from kernel.acts.scope import allowed_acts_scope, unrestricted_acts_scope
from kernel.action_context import ActionFrame, frame_scope
from kernel.atomic import atomic_operation
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.events import FORM_SYNC
from sync.tasks import spawn_task
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase, ToolsContractCase, as_module


#: Тела актов — без замыканий (гейт 041 §2): счётчики вызовов — на уровне модуля теста.
_CALLS = []


def ping():
    return 'pong'


def counting():
    _CALLS.append(1)
    return 'x'


def probe():
    _CALLS.append(1)
    return 'ok'


class ActsScopeMechanicsTest(ToolsContractCase):
    """Механика скоупа — у менеджера актов, независимо от тулов."""

    def setUp(self):
        super().setUp()
        self.kernel = self.make_tools_kernel()
        with as_module('m'):
            self.act = self.kernel.acts.kernel_register_act_atomic('m.ping', ping, ('test',), (), SYNC, 'ping',
                                                                   kind=KIND_ATOMIC)
            self.act2 = self.kernel.acts.kernel_register_act_atomic('m.other', ping, ('test',), (), SYNC, 'other',
                                                                    kind=KIND_ATOMIC)

    def test_scope_allows_by_pattern_and_refuses_the_rest_before_the_body(self):
        _CALLS.clear()
        with as_module('m'):
            act = self.kernel.acts.kernel_register_act_atomic('m.count', counting, ('test',), (), SYNC, 'c',
                                                              kind=KIND_ATOMIC)
        with as_module('m'):
            with allowed_acts_scope(('m.pi*',)):
                self.assertEqual(self.act.run().value, 'pong')
                with self.assertRaises(ActNotAllowedError) as caught:
                    act.run()
                self.assertIn('m.count', str(caught.exception))
                self.assertIn('m.pi*', str(caught.exception))
            self.assertEqual(_CALLS, [], 'тело акта не вызывалось')
            with allowed_acts_scope(()):
                with self.assertRaises(ActNotAllowedError):
                    self.act.run()
            self.assertEqual(act.run().value, 'x', 'вне скоупа ограничения нет')
            with allowed_acts_scope(('*',)):
                self.assertEqual(act.run().value, 'x')

    def test_nested_scope_replaces_and_unrestricted_scope_lifts(self):
        with as_module('m'):
            with allowed_acts_scope(('m.ping',)):
                with allowed_acts_scope(('m.other',)):
                    self.assertEqual(self.act2.run().value, 'pong')
                    with self.assertRaises(ActNotAllowedError):
                        self.act.run()
                    with unrestricted_acts_scope():
                        self.assertEqual(self.act.run().value, 'pong')
                    with self.assertRaises(ActNotAllowedError):
                        self.act.run()
                self.assertEqual(self.act.run().value, 'pong', 'выход из вложенного возвращает внешний')
                with self.assertRaises(ActNotAllowedError):
                    self.act2.run()

    def test_restriction_travels_with_the_context_into_tasks_and_threads(self):
        with as_module('m'), allowed_acts_scope(()):
            context = contextvars.copy_context()
        with self.assertRaises(ActNotAllowedError):
            context.run(self.act.run)

    def test_kernel_operations_open_the_unrestricted_scope(self):
        room_id, root = self.room(self.kernel)
        with as_module('m'), allowed_acts_scope(()):
            message_id = self.kernel.activities.kernel_add_message_atomic(root, Message((TextChunk('hi'),)))
        self.assertIsNotNone(self.kernel.activities.kernel_get_message_atomic(root, message_id).time,
                             'метка времени поставлена актом часов из-под антискоупа операции ядра')


class ToolExternalFlagTest(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        self.room_id, self.root = self.room(self.kernel)
        _CALLS.clear()
        with as_module('net'):
            self.act = self.kernel.acts.kernel_register_act_atomic('net.probe', probe, ('net',), (), SYNC, 'probe',
                                                                   kind=KIND_ATOMIC)

    async def test_act_from_a_tool_without_the_flag_is_refused_before_the_body(self):
        errors = []

        async def internal(**kwargs):
            try:
                self.act.run()
            except ActNotAllowedError as error:
                errors.append(str(error))
                raise

        async def external(**kwargs):
            return self.act.run().value

        self.register(self.kernel, 'internal', internal, external=False)
        self.register(self.kernel, 'external', external, external=True)
        payload = await self.run_tool(self.kernel, self.root, 'internal')
        self.assertEqual(payload.outcome, 'error')
        self.assertEqual(len(errors), 1)
        self.assertIn('internal', errors[0])
        self.assertIn('net.probe', errors[0])
        self.assertEqual(_CALLS, [], 'тело акта не вызывалось')
        payload = await self.run_tool(self.kernel, self.root, 'external')
        self.assertEqual(payload.outcome, 'result')
        self.assertEqual(_CALLS, [1])

    async def test_a_tool_without_the_flag_still_writes_to_its_feed(self):
        async def chatty(**kwargs):
            activity = self.kernel.tools.kernel_get_current_activity_atomic()
            activity.feed.add_message_atomic(Message((TextChunk('progress'),)))
            return 'done'

        self.register(self.kernel, 'chatty', chatty, external=False)
        payload = await self.run_tool(self.kernel, self.root, 'chatty')
        self.assertEqual(payload.outcome, 'result')

    async def test_public_function_and_own_task_inherit_the_restriction(self):
        outcomes = {}

        def public_function_of_another_module():
            with frame_scope(ActionFrame(kind='public_function', module='helper', entity='helper_ping')):
                return self.act.run().value

        async def via_public(**kwargs):
            try:
                public_function_of_another_module()
                outcomes['public'] = 'allowed'
            except ActNotAllowedError:
                outcomes['public'] = 'refused'

        async def via_task(**kwargs):
            async def child():
                return self.act.run().value
            handle = spawn_task(child, name='child')
            try:
                await handle.result_async(lambda: True)
                outcomes['task'] = 'allowed'
            except ActNotAllowedError:
                outcomes['task'] = 'refused'

        self.register(self.kernel, 'via_public', via_public, external=False)
        self.register(self.kernel, 'via_task', via_task, external=False)
        await self.run_tool(self.kernel, self.root, 'via_public')
        await self.run_tool(self.kernel, self.root, 'via_task')
        self.assertEqual(outcomes, {'public': 'refused', 'task': 'refused'})

    async def test_sync_handler_of_another_module_inside_the_body_is_not_restricted(self):
        seen = []

        def handler(payload):
            seen.append(self.act.run().value)

        with as_module('watcher'):
            self.kernel.events.kernel_subscribe_atomic('after_kernel_add_message_atomic', handler, FORM_SYNC)

        async def writer(**kwargs):
            activity = self.kernel.tools.kernel_get_current_activity_atomic()
            activity.feed.add_message_atomic(Message((TextChunk('x'),)))

        self.register(self.kernel, 'writer', writer, external=False)
        payload = await self.run_tool(self.kernel, self.root, 'writer')
        self.assertEqual(payload.outcome, 'void')
        self.assertEqual(seen, ['ok'])

    async def test_nested_tool_is_judged_by_its_own_flag(self):
        outcomes = {}

        async def outer(**kwargs):
            activity = self.kernel.tools.kernel_get_current_activity_atomic()
            inner_id = self.launch(self.kernel, activity.id, 'inner', module='tester')
            await self.wait_gone(self.kernel, inner_id)

        async def inner(**kwargs):
            outcomes['inner'] = self.act.run().value

        self.register(self.kernel, 'outer', outer, external=False)
        self.register(self.kernel, 'inner', inner, external=True)
        payload = await self.run_tool(self.kernel, self.root, 'outer')
        self.assertEqual(payload.outcome, 'void')
        self.assertEqual(outcomes, {'inner': 'ok'})


def vital_probe():
    return 'vital'


class _ProbeOperations:
    """Операции ядра для проверки перечня актов жизнедеятельности (заход К-4 ТЗ 2.6, приложение 06b §2.1):
    класс с замком ядра, как у подсистемы; тела операций — акт тестового модуля либо часы ядра."""

    def __init__(self, kernel, act):
        self._kernel = kernel
        self._act = act

    @atomic_operation('test.op_with_foreign_act')
    def run_foreign_act_atomic(self):
        return self._act.run().value

    @atomic_operation('test.op_with_clock')
    def run_clock_atomic(self):
        from kernel import system_acts
        return system_acts.monotonic()

    @atomic_operation('test.op_with_vital_act')
    def run_vital_act_atomic(self):
        return self._kernel.acts.kernel_get_act_atomic('sys.pid').run().value


class VitalActsTest(ToolsContractCase):
    """Антискоуп операций — явный перечень `KERNEL_VITAL_ACTS`, а не «всё снято» (06b §2.1): ограничение вызвавшего
    действует на всё, что ядро зовёт внутри операции сверх перечня."""

    def setUp(self):
        super().setUp()
        self.kernel = self.make_tools_kernel()
        with as_module('m'):
            self.act = self.kernel.acts.kernel_register_act_atomic('m.vital_probe', vital_probe, ('test',), (), SYNC,
                                                                   'probe', kind=KIND_ATOMIC)
        self.ops = _ProbeOperations(self.kernel, self.act)

    def test_the_list_is_a_constant_of_the_acts_manager(self):
        from kernel.acts.scope import KERNEL_VITAL_ACTS
        self.assertEqual(KERNEL_VITAL_ACTS, ('sys.time.*', 'sys.random.*', 'sys.pid', 'sys.locale', 'block.*', 'watch.*', 'global.var.*'))

    def test_operation_under_a_restriction_allows_only_vital_acts(self):
        with as_module('m'), allowed_acts_scope(()):
            self.assertIsInstance(self.ops.run_clock_atomic(), (int, float), 'часы ядра — акт жизнедеятельности')
            self.assertIsInstance(self.ops.run_vital_act_atomic(), int)
            with self.assertRaises(ActNotAllowedError) as caught:
                self.ops.run_foreign_act_atomic()
            self.assertIn('m.vital_probe', str(caught.exception))
        with as_module('m'):
            self.assertEqual(self.ops.run_foreign_act_atomic(), 'vital', 'без ограничения операция зовёт любой акт')

    def test_message_with_a_timestamp_still_lands_from_a_restricted_body(self):
        room_id, root = self.room(self.kernel)
        with as_module('m'), allowed_acts_scope(()):
            message_id = self.kernel.activities.kernel_add_message_atomic(root, Message((TextChunk('под запретом'),)))
        self.assertIsNotNone(self.kernel.activities.kernel_get_message_atomic(root, message_id).time)

    def test_door_check_sees_the_caller_restriction_through_the_operation(self):
        """Проверка на двери (06b §2.2) смотрит на ограничение вызвавшего, а не на перечень операции."""
        from kernel.acts.scope import caller_allows, check_door_acts
        with as_module('m'):
            self.assertTrue(caller_allows('stdio.write_sync'))
            with allowed_acts_scope(()):
                self.assertFalse(caller_allows('stdio.write_sync'))
                with self.assertRaises(ActNotAllowedError) as caught:
                    check_door_acts(('stdio.write_sync', 'environment.write'), 'рассылка')
                self.assertIn('stdio.write_sync', str(caught.exception))
                self.assertIn('рассылка', str(caught.exception))
            with allowed_acts_scope(('*',)):
                check_door_acts(('stdio.write_sync',), 'рассылка')
