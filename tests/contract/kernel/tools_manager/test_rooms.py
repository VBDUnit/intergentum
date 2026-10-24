# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.10 §3 п.11 (приложение §4а, третий круг): комната носит имя породившего комнатного тула (от двери — без
имени тула); два вида комнатных тулов —
`kernel_register_tool_room_tool_atomic` (корень из нагрузки под `tool`) и `kernel_register_agent_room_tool_atomic`
(синхронная функция настройки корневой под замком); создание комнаты одной атомарной операцией из
`kernel_create_tool_activity_atomic` (одна активность на вызов, корневая и общая лента в той же операции, первого
сообщения у комнаты нет); двери `kernel_create_tool_room_atomic` / `kernel_create_agent_room_atomic`; функция-проверка;
изоляция; `RoomToolInfo` / `RoomToolChanges`; таймаут — снос."""
import asyncio

from kernel.activities import ActivityParamsError, IsolationNotSupportedError
from kernel.entities.activity import (ISOLATION_CONTAINER, ISOLATION_PROCESS, AgentActivityParams, LocalRoomActivity,
                                      RemoteContainerRoomActivity, RemoteProcessRoomActivity, RemoteRoomActivity,
                                      RoomActivity, ToolActivity, ToolLaunchParams)
from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import RoomId
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.lib import strict_yaml
from kernel.tools import (RoomAgentRootCreateParameters, RoomRootCreateParameters, RoomToolChanges, RoomToolInfo,
                          RoomToolRootCreateParameters, ToolArgumentsError, ToolChanges, ToolInUseError, ToolInfo,
                          ToolNotFoundError, ToolRegistrationError)
from tests.contract.kernel.tools_manager._support import (A, SECRET_PLACEHOLDER, TOOL_FINISHED, ToolsAsyncContractCase,
                                                          ToolsContractCase, as_activity, as_module, keep)

#: «Память модуля ролей»: роли прочитаны при старте, функция настройки берёт их отсюда (без замыканий).
ROLES = {'helper': 'You help with everything.', 'reviewer': 'You review.'}
AGENT_ARGUMENTS = (A('role'), A('task'), A('isolation', optional=True))
TOOL_ARGUMENTS = (A('isolation', optional=True),)


def configure_agent_room(agent, role, task, isolation=None):
    """Функция настройки корневой (приложение §4а): сообщения роли и задачи, мета — как это делает `create_agent`."""
    prose = ROLES[role]
    agent.feed.insert_message_at_atomic(0, Message((TextChunk(f'role: {role}\n{prose}'),), author=agent.id))
    agent.meta.set(AREA_GLOBAL, 'role', role)
    agent.feed.add_message_atomic(Message((TextChunk(task),), author=agent.id))
    return True


def refuse_agent_room(agent, role, task, isolation=None):
    agent.feed.add_message_atomic(Message((TextChunk('half done'),), author=agent.id))
    return False


def delete_root_in_configure(agent, role, task, isolation=None):
    agent.delete_atomic()
    return True


async def async_configure(agent, **arguments):
    return True


class RoomToolRegistrationTest(ToolsContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_tools_kernel()
        self.tools = self.kernel.tools

    def test_there_is_no_kernel_room_tool(self):
        self.assertFalse(self.tools.kernel_tool_exists_atomic('room'))
        room_id, root = self.room(self.kernel)
        room = self.kernel.activities.kernel_get_activity_atomic(room_id)
        self.assertEqual((room.tool_name, room.tool_owner), (None, None), 'комнату от двери породил не тул')
        self.assertEqual(self.kernel.activities.kernel_get_activity_info_atomic(room_id).tool_name, None)
        with self.assertRaises(ToolNotFoundError):
            self.launch(self.kernel, root, 'room')

    def test_two_kinds_of_room_tools(self):
        tool_room = self.register_tool_room(self.kernel, 'tool_room', TOOL_ARGUMENTS, isolation_argument='isolation')
        self.assertIsInstance(tool_room, RoomToolInfo)
        self.assertIsInstance(tool_room, ToolInfo)
        self.assertEqual((tool_room.owner, tool_room.external, tool_room.wraps_next_call), ('tester', False, True))
        self.assertIsInstance(tool_room.root, RoomToolRootCreateParameters)
        self.assertEqual(tool_room.root.isolation_argument, 'isolation')
        agent_room = self.register_agent_room(self.kernel, 'create_agent_room', configure_agent_room, AGENT_ARGUMENTS,
                                              isolation_argument='isolation')
        self.assertIsInstance(agent_room, RoomToolInfo)
        self.assertEqual(agent_room.wraps_next_call, False)
        self.assertIsInstance(agent_room.root, RoomAgentRootCreateParameters)
        self.assertIs(agent_room.root.configure, configure_agent_room)
        self.assertTrue(issubclass(RoomToolRootCreateParameters, RoomRootCreateParameters))
        self.assertTrue(issubclass(RoomAgentRootCreateParameters, RoomRootCreateParameters))
        self.register(self.kernel, 'plain')
        self.assertNotIsInstance(self.tools.kernel_get_tool_info_atomic('plain'), RoomToolInfo)

    def test_registration_gates(self):
        outer = 1

        def closure(agent, **arguments):
            return outer > 0

        def nested(agent, **arguments):
            return True

        with self.subTest('async-функция настройки'), self.assertRaises(ToolRegistrationError):
            self.register_agent_room(self.kernel, 'r1', async_configure, AGENT_ARGUMENTS)
        with self.subTest('замыкание'), self.assertRaises(ToolRegistrationError):
            self.register_agent_room(self.kernel, 'r2', closure, AGENT_ARGUMENTS)
        with self.subTest('вложенная функция'), self.assertRaises(ToolRegistrationError):
            self.register_agent_room(self.kernel, 'r3', nested, AGENT_ARGUMENTS)
        with self.subTest('не функция'), self.assertRaises(ToolRegistrationError):
            self.register_agent_room(self.kernel, 'r4', object(), AGENT_ARGUMENTS)
        with self.subTest('декларация не того класса'), self.assertRaises(ToolRegistrationError):
            self.register_agent_room(self.kernel, 'r5', configure_agent_room, AGENT_ARGUMENTS,
                                     root=RoomToolRootCreateParameters())
        with self.subTest('аргумент изоляции отсутствует'), self.assertRaises(ToolRegistrationError):
            self.register_tool_room(self.kernel, 'r6', (), isolation_argument='isolation')
        with self.subTest('аргумент изоляции — вложения'), self.assertRaises(ToolRegistrationError):
            self.register_tool_room(self.kernel, 'r7', (A('isolation', kind='chunks', optional=True),),
                                    isolation_argument='isolation')
        with self.subTest('тело не принимается'), self.assertRaises(TypeError):
            self.register_agent_room(self.kernel, 'r8', configure_agent_room, AGENT_ARGUMENTS, body=async_configure)
        with self.subTest('флаг внешнего взаимодействия не принимается'), self.assertRaises(TypeError):
            self.register_tool_room(self.kernel, 'r9', TOOL_ARGUMENTS, external=True)
        with self.subTest('wraps_next_call не принимается'), self.assertRaises(TypeError):
            self.register_agent_room(self.kernel, 'r10', configure_agent_room, AGENT_ARGUMENTS, wraps_next_call=True)
        self.assertFalse(any(self.tools.kernel_tool_exists_atomic(f'r{i}') for i in range(1, 11)))

    def test_update_takes_the_matching_changes_descriptor_only(self):
        self.register_agent_room(self.kernel, 'create_agent_room', configure_agent_room, AGENT_ARGUMENTS)
        self.register_tool_room(self.kernel, 'tool_room', TOOL_ARGUMENTS, isolation_argument='isolation')
        self.register(self.kernel, 'plain')
        with as_module('tester'):
            with self.assertRaises(ToolRegistrationError):
                self.tools.kernel_update_tool_atomic('plain', RoomToolChanges(group='g'))
            with self.assertRaises(ToolRegistrationError):
                self.tools.kernel_update_tool_atomic('create_agent_room', ToolChanges(group='g'))
            replaced = RoomAgentRootCreateParameters(refuse_agent_room)
            info = self.tools.kernel_update_tool_atomic('create_agent_room', RoomToolChanges(root=replaced, group='rooms'))
            self.assertEqual((info.root.configure, info.group), (refuse_agent_room, 'rooms'))
            with self.assertRaises(ToolRegistrationError):
                self.tools.kernel_update_tool_atomic('create_agent_room', RoomToolChanges(wraps_next_call=True))
            with self.assertRaises(ToolRegistrationError):
                self.tools.kernel_update_tool_atomic('tool_room', RoomToolChanges(wraps_next_call=False))
            with self.assertRaises(ToolRegistrationError):
                self.tools.kernel_update_tool_atomic('tool_room', RoomToolChanges(root=replaced))
            with self.assertRaises(ToolRegistrationError):
                self.tools.kernel_update_tool_atomic('tool_room', RoomToolChanges(arguments=()))

    def test_delete_refuses_while_a_room_spawned_by_the_tool_lives(self):
        self.register_agent_room(self.kernel, 'create_agent_room', configure_agent_room, AGENT_ARGUMENTS)
        room_id, _ = self.room(self.kernel)
        nested = self.launch(self.kernel, room_id, 'create_agent_room', (('role', 'helper'), ('task', 't')))
        with as_module('tester'), self.assertRaises(ToolInUseError) as caught:
            self.tools.kernel_delete_tool_atomic('create_agent_room')
        self.assertEqual(caught.exception.activity_ids, (nested,))


class RoomCreationTest(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        self.acts = self.kernel.activities
        self.tools = self.kernel.tools
        # Флаги режимов при регистрации (ТЗ 1.14 §1 п.10): разрешены все три — недоступность среды видна отказом.
        self.register_agent_room(self.kernel, 'create_agent_room', configure_agent_room, AGENT_ARGUMENTS,
                                 root=RoomAgentRootCreateParameters(configure_agent_room, 'isolation', allow_process=True,
                                                                    allow_container=True), module='roles')
        self.register_tool_room(self.kernel, 'tool_room', TOOL_ARGUMENTS, isolation_argument='isolation')
        self.outer_room, self.outer_root = self.room(self.kernel)

    def test_hierarchy(self):
        self.assertTrue(issubclass(LocalRoomActivity, RoomActivity))
        self.assertTrue(issubclass(RemoteProcessRoomActivity, RemoteRoomActivity))
        self.assertTrue(issubclass(RemoteContainerRoomActivity, RemoteRoomActivity))
        self.assertTrue(issubclass(RemoteRoomActivity, RoomActivity))
        self.assertTrue(issubclass(RoomActivity, ToolActivity))
        for cls in (RoomActivity, RemoteRoomActivity):
            with self.assertRaises(TypeError):
                cls(None, None, None, None, None, None, (), None, None, (), False, None)

    async def test_agent_room_is_one_activity_configured_under_the_lock(self):
        events = self.collect(self.kernel, 'after_kernel_create_agent_room_atomic')
        adds = self.collect(self.kernel, 'after_kernel_add_message_atomic')
        room_id = self.launch(self.kernel, self.outer_root, 'create_agent_room', (('role', 'helper'), ('task', 'summarize')))
        self.assertIsInstance(room_id, RoomId)
        room = self.acts.kernel_get_activity_atomic(room_id)
        self.assertIsInstance(room, LocalRoomActivity)
        self.assertEqual((room.tool_name, room.tool_owner), ('create_agent_room', 'roles'), 'имя и владелец — породившего тула')
        self.assertEqual(room.arguments, (('role', 'helper'), ('task', 'summarize')))
        root = self.acts.kernel_get_activity_atomic(room.root_id)
        self.assertEqual((root.room_id, root.emitter_id, root.is_root), (room_id, room_id, True))
        self.assertEqual(root.meta.get(AREA_GLOBAL, 'role'), 'helper', 'мету положила функция настройки')
        texts = self.texts(self.kernel, room.root_id)
        self.assertEqual(texts, [f'role: helper\n{ROLES["helper"]}', 'summarize'], 'первого сообщения комнаты нет')
        self.assertEqual([self.acts.kernel_get_message_at_atomic(room.root_id, i).author for i in (0, 1)],
                         [room.root_id, room.root_id])
        self.assertEqual([p.activity_id for p in adds], [room.root_id], 'сообщение задачи — штатным событием')
        self.assertEqual(self.acts.kernel_get_child_activities_atomic(self.outer_root), (room_id,))
        await self.wait_for(lambda: any(r.activity_id == room_id for r in self.tools.kernel_get_running_tools_atomic()))
        records = [r for r in self.tools.kernel_get_running_tools_atomic() if r.room_id == self.outer_room]
        self.assertEqual([(r.activity_id, r.tool_name, r.owner) for r in records], [(room_id, 'create_agent_room', 'roles')],
                         'одна запись на комнату — ядерный ждун под именем породившего тула')
        self.assertEqual([(p.kind, p.activity_id, p.root_activity_id) for p in events], [('room', room_id, room.root_id)])

    async def test_configure_refusal_error_and_deleted_root_end_the_room_with_an_error(self):
        finished = self.collect(self.kernel, TOOL_FINISHED)
        texts = {}
        self.subscribe(self.kernel, TOOL_FINISHED, lambda p: keep(texts, p.activity_id, self.texts(self.kernel, p.activity_id)))
        for name, configure, argument in (('refusing_room', refuse_agent_room, 'helper'),
                                          ('raising_room', configure_agent_room, 'nobody'),
                                          ('deleting_room', delete_root_in_configure, 'helper')):
            with self.subTest(name=name):
                self.register_agent_room(self.kernel, name, configure, AGENT_ARGUMENTS, module='roles')
                room_id = self.launch(self.kernel, self.outer_root, name, (('role', argument), ('task', 't')))
                self.assertIsInstance(room_id, RoomId)
                self.assertFalse(self.acts.kernel_activity_exists_atomic(room_id), 'комната завершилась с ошибкой')
                payload = [p for p in finished if p.activity_id == room_id][0]
                self.assertEqual((payload.tool_name, payload.outcome), (name, 'error'))
                self.assertIn(name, texts[room_id][-1])
                if name == 'raising_room':
                    self.assertIn('KeyError', payload.error_text)
        self.assertEqual(self.acts.kernel_get_child_activities_atomic(self.outer_root), ())

    async def test_tool_room_takes_its_root_from_the_wrapped_call(self):
        async def answer(x):
            return f'the answer to {x}'

        self.register(self.kernel, 'answer', answer, (A('x'),))
        finished = self.collect(self.kernel, TOOL_FINISHED)
        events = self.collect(self.kernel, 'after_kernel_create_tool_room_atomic')
        texts = {}
        self.subscribe(self.kernel, TOOL_FINISHED, lambda p: texts.__setitem__(p.activity_id, self.texts(self.kernel, p.activity_id)))
        room_id = self.launch(self.kernel, self.outer_root, 'tool_room', (('tool', ToolLaunchParams('answer', (('x', '1'),))),))
        room = self.acts.kernel_get_activity_atomic(room_id)
        self.assertEqual((room.tool_name, room.tool_owner), ('tool_room', 'tester'))
        self.assertEqual(dict(room.arguments)['tool'].tool_name, 'answer')
        root = self.acts.kernel_get_activity_atomic(room.root_id)
        self.assertIsInstance(root, ToolActivity)
        self.assertEqual((root.tool_name, root.arguments), ('answer', (('x', '1'),)))
        first = self.texts(self.kernel, room.root_id)
        self.assertEqual(len(first), 1, 'только первое сообщение корневого тула')
        self.assertTrue(first[0].casefold().startswith('# tool `answer`'))
        self.assertEqual([(p.kind, p.root_activity_id) for p in events], [('room', root.id)])
        await self.wait_gone(self.kernel, room_id)
        self.assertFalse(self.acts.kernel_activity_exists_atomic(root.id))
        self.assertEqual([(p.tool_name, p.outcome) for p in finished if p.activity_id in (room_id, root.id)],
                         [('answer', 'result'), ('tool_room', 'void')], 'сначала корневая, потом комната')
        self.assertEqual(texts[room_id][-1], 'the answer to 1', 'ответ комнаты — ответ корневой')

    def test_payload_gates(self):
        self.register(self.kernel, 'answer', arguments=(A('x'),))
        with self.subTest('нагрузки нет'), self.assertRaises(ToolArgumentsError):
            self.launch(self.kernel, self.outer_root, 'tool_room')
        with self.subTest('нагрузка — незарегистрированный тул'), self.assertRaises(ToolNotFoundError):
            self.launch(self.kernel, self.outer_root, 'tool_room', (('tool', ToolLaunchParams('nope')),))
        with self.subTest('нагрузка с неверными аргументами'), self.assertRaises(ToolArgumentsError):
            self.launch(self.kernel, self.outer_root, 'tool_room', (('tool', ToolLaunchParams('answer')),))
        with self.subTest('нагрузка — комнатный тул'), self.assertRaises(ToolArgumentsError):
            self.launch(self.kernel, self.outer_root, 'tool_room',
                        (('tool', ToolLaunchParams('create_agent_room', (('role', 'helper'), ('task', 't')))),))
        with self.subTest('нагрузка обычному тулу без wraps_next_call'), self.assertRaises(ToolArgumentsError):
            self.launch(self.kernel, self.outer_root, 'answer', (('x', '1'), ('tool', ToolLaunchParams('answer', (('x', '2'),)))))
        with self.subTest('под именем tool — не вызов'), self.assertRaises(TypeError):
            ToolLaunchParams('tool_room', (('tool', 'answer'),))
        self.assertEqual(self.acts.kernel_get_child_activities_atomic(self.outer_root), ())

    async def test_secrets_of_the_payload_are_masked_by_the_root_tool_registration(self):
        seen = {}

        async def login(user, password):
            seen['password'] = password
            return 'ok'

        self.register(self.kernel, 'login', login, (A('user'), A('password', secret=True)))
        room_id = self.launch(self.kernel, self.outer_root, 'tool_room',
                              (('tool', ToolLaunchParams('login', (('user', 'bob'), ('password', 'pw')))),))
        room = self.acts.kernel_get_activity_atomic(room_id)
        root = self.acts.kernel_get_activity_atomic(room.root_id)
        first = self.texts(self.kernel, room.root_id)
        self.assertNotIn('pw', ''.join(first))
        self.assertEqual(strict_yaml.loads(first[0])[0]['password'], SECRET_PLACEHOLDER['en'])
        self.assertEqual(dict(root.arguments)['password'], SECRET_PLACEHOLDER['en'])
        self.assertEqual(dict(room.arguments)['tool'].arguments, (('user', 'bob'), ('password', SECRET_PLACEHOLDER['en'])))
        await self.wait_gone(self.kernel, room_id)
        self.assertEqual(seen['password'], 'pw', 'телу — настоящее')

    def test_isolation_argument(self):
        with self.assertRaises(IsolationNotSupportedError):
            self.launch(self.kernel, self.outer_root, 'create_agent_room', (('role', 'helper'), ('task', 't'), ('isolation', ISOLATION_PROCESS)))
        with self.assertRaises(IsolationNotSupportedError):
            self.launch(self.kernel, self.outer_root, 'create_agent_room', (('role', 'helper'), ('task', 't'), ('isolation', ISOLATION_CONTAINER)))
        with self.assertRaises(ToolArgumentsError):
            self.launch(self.kernel, self.outer_root, 'create_agent_room', (('role', 'helper'), ('task', 't'), ('isolation', 'moon')))
        self.assertEqual(self.acts.kernel_get_child_activities_atomic(self.outer_root), ())

    async def test_launch_check_defers_the_configuration_of_an_agent_room(self):
        gate = []

        async def check():
            while not gate:
                await asyncio.sleep(0.01)
            return gate[0]

        room_id = self.launch(self.kernel, self.outer_root, 'create_agent_room', (('role', 'helper'), ('task', 'go')),
                              launch_check=check)
        room = self.acts.kernel_get_activity_atomic(room_id)
        self.assertTrue(room.launch_checked)
        await asyncio.sleep(0.05)
        self.assertEqual(self.texts(self.kernel, room.root_id), [], 'настройка ждёт проверку')
        self.assertIsNone(room.root_activity_atomic().meta.try_get(AREA_GLOBAL, 'role')[1])
        gate.append(True)
        await self.wait_for(lambda: len(self.texts(self.kernel, room.root_id)) == 2)
        self.assertEqual(self.texts(self.kernel, room.root_id)[1], 'go')
        self.assertEqual(room.root_activity_atomic().meta.get(AREA_GLOBAL, 'role'), 'helper')
        self.assertTrue(self.acts.kernel_activity_exists_atomic(room_id))

    async def test_launch_check_refusal_tears_the_agent_room_down(self):
        async def refuse():
            return False

        finished = self.collect(self.kernel, TOOL_FINISHED)
        texts = {}
        self.subscribe(self.kernel, TOOL_FINISHED, lambda p: keep(texts, 'feed', self.texts(self.kernel, p.activity_id)))
        room_id = self.launch(self.kernel, self.outer_root, 'create_agent_room', (('role', 'helper'), ('task', 'go')),
                              launch_check=refuse)
        root_id = self.acts.kernel_get_activity_atomic(room_id).root_id
        await self.wait_gone(self.kernel, room_id)
        self.assertFalse(self.acts.kernel_activity_exists_atomic(root_id), 'снос вместе с корневой')
        payload = [p for p in finished if p.activity_id == room_id][0]
        self.assertEqual((payload.tool_name, payload.outcome), ('create_agent_room', 'error'))
        self.assertNotIn('go', texts['feed'], 'настройка так и не была вызвана')

    async def test_launch_check_of_a_tool_room_goes_to_the_root(self):
        async def refuse():
            return False

        self.register(self.kernel, 'answer')
        finished = self.collect(self.kernel, TOOL_FINISHED)
        room_id = self.launch(self.kernel, self.outer_root, 'tool_room', (('tool', ToolLaunchParams('answer')),), launch_check=refuse)
        room = self.acts.kernel_get_activity_atomic(room_id)
        self.assertTrue(room.root_activity_atomic().launch_checked)
        self.assertTrue(room.launch_checked)
        await self.wait_gone(self.kernel, room_id)
        self.assertEqual([(p.tool_name, p.outcome) for p in finished if p.tool_name in ('answer', 'tool_room')],
                         [('answer', 'error'), ('tool_room', 'void')])

    async def test_programmatic_doors_with_ready_parameters(self):
        agent_events = self.collect(self.kernel, 'after_kernel_create_agent_room_atomic')
        tool_events = self.collect(self.kernel, 'after_kernel_create_tool_room_atomic')
        start = (Message((TextChunk('role: helper'),)), Message((TextChunk('task: summarize'),)))
        with as_module('tester'):
            room_id = self.acts.kernel_create_agent_room_atomic(None, AgentActivityParams(start_messages=start))
        room = self.acts.kernel_get_activity_atomic(room_id)
        self.assertIsNone(room.emitter_id)
        self.assertEqual((room.tool_name, room.tool_owner, room.arguments), (None, None, ()), 'породил не тул')
        self.assertEqual(self.texts(self.kernel, room.root_id), ['role: helper', 'task: summarize'])
        self.assertEqual(self.acts.kernel_get_message_at_atomic(room.root_id, 0).author, room.root_id, 'автор по умолчанию — корневая')
        self.register(self.kernel, 'noop')
        with as_module('tester'):
            nested = self.acts.kernel_create_tool_room_atomic(
                self.outer_root, ToolLaunchParams('noop', start_messages=(Message((TextChunk('hint'),)),)))
        nested_room = self.acts.kernel_get_activity_atomic(nested)
        self.assertEqual((nested_room.tool_name, nested_room.arguments), (None, ()))
        nested_texts = self.texts(self.kernel, nested_room.root_id)
        self.assertTrue(nested_texts[0].startswith('# '), 'первое сообщение корневого тула')
        self.assertEqual(nested_texts[1], 'hint')
        self.assertEqual([p.activity_id for p in agent_events], [room_id])
        self.assertEqual([p.activity_id for p in tool_events], [nested])
        with as_module('tester'), self.assertRaises(ToolNotFoundError):
            self.acts.kernel_create_tool_room_atomic(None, ToolLaunchParams('nope'))
        with as_module('tester'), self.assertRaises(ToolArgumentsError):
            self.acts.kernel_create_tool_room_atomic(None, ToolLaunchParams('tool_room'))
        with as_module('tester'), self.assertRaises(IsolationNotSupportedError):
            self.acts.kernel_create_agent_room_atomic(None, AgentActivityParams(), isolation=ISOLATION_PROCESS)
        with as_activity('tester', self.outer_root, self.outer_room), self.assertRaises(ActivityParamsError):
            self.acts.kernel_create_agent_room_atomic(None, AgentActivityParams())
        with as_module('tester'):
            self.acts.kernel_delete_room_long_atomic(room_id)
            self.acts.kernel_delete_room_long_atomic(nested)

    async def test_timeout_of_a_room_tool_tears_the_room_down(self):
        self.register_agent_room(self.kernel, 'short_room', configure_agent_room, AGENT_ARGUMENTS, default_timeout=1,
                                 module='roles')
        finished = self.collect(self.kernel, TOOL_FINISHED)
        room_id = self.launch(self.kernel, self.outer_root, 'short_room', (('role', 'helper'), ('task', 't')))
        root_id = self.acts.kernel_get_activity_atomic(room_id).root_id
        await self.wait_gone(self.kernel, room_id, seconds=5)
        self.assertFalse(self.acts.kernel_activity_exists_atomic(root_id))
        payload = [p for p in finished if p.activity_id == room_id][0]
        self.assertEqual((payload.outcome, payload.stop_reason), ('stopped', 'timeout'))


class RetireRoomRaceTest(ToolsAsyncContractCase):
    """ТЗ 1.15ж, пакет 2.7 (X-22): выгрузка модуля сносит комнаты его комнатных тулов; комната, снесённая другим
    потоком между «есть ли она» и сносом, — не ошибка выгрузки: проверка и снос — одна операция под замком."""

    async def test_room_removed_by_someone_else_during_retire_does_not_break_the_unload(self):
        kernel = self.make_tools_kernel()
        activities = kernel.activities
        room_id, root = self.room(kernel)
        original = activities.kernel_activity_exists_atomic
        tripped = []

        def exists_then_someone_deletes(activity_id):
            result = original(activity_id)
            if activity_id == room_id and not tripped:
                tripped.append(True)
                activities.kernel_delete_room_long_atomic(room_id)       # «другой поток» снёс комнату
            return result
        activities.kernel_activity_exists_atomic = exists_then_someone_deletes
        self.addCleanup(lambda: setattr(activities, 'kernel_activity_exists_atomic', original))
        kernel.tools._retire_tools_of_atomic = lambda module, reason: (room_id,)
        self.assertTrue(await kernel.tools.kernel_retire_tools_of_async('tester', kernel.tools.STOP_UNLOADED))
        self.assertFalse(original(room_id))

    async def test_tolerant_room_deletion_reports_whether_it_deleted(self):
        kernel = self.make_tools_kernel()
        room_id, _root = self.room(kernel)
        self.assertTrue(kernel.activities.kernel_delete_room_if_exists_long_atomic(room_id))
        self.assertFalse(kernel.activities.kernel_delete_room_if_exists_long_atomic(room_id))
