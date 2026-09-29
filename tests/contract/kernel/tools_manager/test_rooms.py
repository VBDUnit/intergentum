# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.10 §3 п.11 (приложение §4а): комнатный тул — особый вид регистрации (без тела, без флага внешнего
взаимодействия, декларация корня данными), создание комнаты одной атомарной операцией из
`kernel_create_tool_activity_atomic` (одна активность на комнату, корневая и общая лента в той же операции, первое
сообщение, ядерный ждун), нагрузка корня-тула под аргументом `tool`, функция-проверка, программная дверь
`kernel_create_room_activity_atomic`, изоляция, `RoomToolInfo` / `RoomToolChanges`, таймаут — снос."""
import asyncio

from kernel.activities import ActivityParamsError, IsolationNotSupportedError
from kernel.entities.activity import (ISOLATION_CONTAINER, ISOLATION_PROCESS, AgentActivityParams, LocalRoomActivity,
                                      RemoteContainerRoomActivity, RemoteProcessRoomActivity, RemoteRoomActivity,
                                      RoomActivity, RoomLaunchParams, ToolActivity, ToolLaunchParams)
from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import RoomId
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.lib import strict_yaml
from kernel.tools import (RoomAgentRootCreateParameters, RoomRootCreateParameters, RoomToolChanges, RoomToolInfo,
                          RoomToolRootCreateParameters, ToolArgumentsError, ToolChanges, ToolInUseError, ToolInfo,
                          ToolNotFoundError, ToolRegistrationError)
from tests.contract.kernel.tools_manager._support import (A, DESCRIPTION, SECRET_PLACEHOLDER, TOOL_FINISHED,
                                                          ToolsAsyncContractCase, ToolsContractCase, as_activity,
                                                          as_module, keep)

AGENT_ROOT = RoomAgentRootCreateParameters(meta_arguments=(('role', AREA_GLOBAL, 'role'),),
                                           message_arguments=('task',), isolation_argument='isolation')
AGENT_ARGUMENTS = (A('role'), A('task'), A('isolation', optional=True))
TOOL_ROOT = RoomToolRootCreateParameters(isolation_argument='isolation')
TOOL_ARGUMENTS = (A('isolation', optional=True),)


class RoomToolRegistrationTest(ToolsContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_tools_kernel()
        self.tools = self.kernel.tools

    def test_room_tool_is_a_special_registration_with_a_root_declaration(self):
        info = self.register_room(self.kernel, 'agent_room', AGENT_ROOT, AGENT_ARGUMENTS)
        self.assertIsInstance(info, RoomToolInfo)
        self.assertIsInstance(info, ToolInfo)
        self.assertEqual((info.name, info.owner, info.external, info.root), ('agent_room', 'tester', False, AGENT_ROOT))
        self.assertIsInstance(self.tools.kernel_get_tool_info_atomic('agent_room'), RoomToolInfo)
        self.assertTrue(self.tools.kernel_tool_exists_atomic('agent_room'))
        self.register(self.kernel, 'plain')
        self.assertNotIsInstance(self.tools.kernel_get_tool_info_atomic('plain'), RoomToolInfo)
        self.assertTrue(issubclass(RoomToolRootCreateParameters, RoomRootCreateParameters))
        self.assertTrue(issubclass(RoomAgentRootCreateParameters, RoomRootCreateParameters))

    def test_registration_gates(self):
        with self.subTest('декларация — не класс декларации'), self.assertRaises(ToolRegistrationError):
            self.register_room(self.kernel, 'r1', object(), AGENT_ARGUMENTS)
        with self.subTest('корень-тул без wraps_next_call'), self.assertRaises(ToolRegistrationError):
            self.register_room(self.kernel, 'r2', TOOL_ROOT, TOOL_ARGUMENTS, wraps_next_call=False)
        with self.subTest('корень-агент с wraps_next_call'), self.assertRaises(ToolRegistrationError):
            self.register_room(self.kernel, 'r3', AGENT_ROOT, AGENT_ARGUMENTS, wraps_next_call=True)
        with self.subTest('объявленный аргумент отсутствует'), self.assertRaises(ToolRegistrationError):
            self.register_room(self.kernel, 'r4', AGENT_ROOT, (A('role'),))
        with self.subTest('аргумент изоляции — вложения'), self.assertRaises(ToolRegistrationError):
            self.register_room(self.kernel, 'r5', TOOL_ROOT, (A('isolation', kind='chunks', optional=True),),
                               wraps_next_call=True)
        with self.subTest('ключ меты не по канону'), self.assertRaises(ToolRegistrationError):
            bad = RoomAgentRootCreateParameters(meta_arguments=(('role', AREA_GLOBAL, 'bad key'),))
            self.register_room(self.kernel, 'r6', bad, (A('role'),))
        with self.subTest('флаг внешнего взаимодействия не принимается'), self.assertRaises(TypeError):
            self.register_room(self.kernel, 'r7', AGENT_ROOT, AGENT_ARGUMENTS, external=True)
        self.assertFalse(any(self.tools.kernel_tool_exists_atomic(f'r{i}') for i in range(1, 8)))

    def test_update_takes_the_matching_changes_descriptor_only(self):
        self.register_room(self.kernel, 'agent_room', AGENT_ROOT, AGENT_ARGUMENTS)
        self.register(self.kernel, 'plain')
        with as_module('tester'):
            with self.assertRaises(ToolRegistrationError):
                self.tools.kernel_update_tool_atomic('plain', RoomToolChanges(root=AGENT_ROOT))
            with self.assertRaises(ToolRegistrationError):
                self.tools.kernel_update_tool_atomic('agent_room', ToolChanges(group='g'))
            narrowed = RoomAgentRootCreateParameters(message_arguments=('task',), isolation_argument='isolation')
            info = self.tools.kernel_update_tool_atomic('agent_room', RoomToolChanges(root=narrowed, group='rooms'))
            self.assertEqual((info.root, info.group), (narrowed, 'rooms'))
            with self.assertRaises(ToolRegistrationError):
                self.tools.kernel_update_tool_atomic('agent_room', RoomToolChanges(wraps_next_call=True))
            with self.assertRaises(ToolRegistrationError):
                self.tools.kernel_update_tool_atomic('agent_room', RoomToolChanges(arguments=(A('role'),)))

    def test_delete_refuses_while_a_room_lives(self):
        self.register_room(self.kernel, 'my_room', AGENT_ROOT, AGENT_ARGUMENTS)
        room_id, _ = self.room(self.kernel)
        nested = self.launch(self.kernel, room_id, 'my_room', (('role', 'r'), ('task', 't')))
        with as_module('tester'), self.assertRaises(ToolInUseError) as caught:
            self.tools.kernel_delete_tool_atomic('my_room')
        self.assertEqual(caught.exception.activity_ids, (nested,))


class RoomCreationTest(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        self.acts = self.kernel.activities
        self.tools = self.kernel.tools
        self.register_room(self.kernel, 'agent_room', AGENT_ROOT, AGENT_ARGUMENTS)
        self.register_room(self.kernel, 'tool_room', TOOL_ROOT, TOOL_ARGUMENTS, wraps_next_call=True)
        self.outer_room, self.outer_root = self.room(self.kernel)

    def test_hierarchy(self):
        self.assertTrue(issubclass(LocalRoomActivity, RoomActivity))
        self.assertTrue(issubclass(RemoteProcessRoomActivity, RemoteRoomActivity))
        self.assertTrue(issubclass(RemoteContainerRoomActivity, RemoteRoomActivity))
        self.assertTrue(issubclass(RemoteRoomActivity, RoomActivity))
        self.assertTrue(issubclass(RoomActivity, ToolActivity))
        for cls in (RoomActivity, RemoteRoomActivity):
            with self.assertRaises(TypeError):
                cls(None, None, None, None, None, None, (), 'agent_room', 'tester', (), False, None)

    async def test_agent_room_is_one_activity_born_as_a_room(self):
        events = self.collect(self.kernel, 'after_kernel_create_room_activity_atomic')
        room_id = self.launch(self.kernel, self.outer_root, 'agent_room', (('role', 'helper'), ('task', 'summarize')))
        self.assertIsInstance(room_id, RoomId)
        room = self.acts.kernel_get_activity_atomic(room_id)
        self.assertIsInstance(room, LocalRoomActivity)
        self.assertEqual((room.tool_name, room.tool_owner), ('agent_room', 'tester'))
        root = self.acts.kernel_get_activity_atomic(room.root_id)
        self.assertEqual((root.room_id, root.emitter_id, root.is_root), (room_id, room_id, True))
        self.assertEqual(root.meta.get(AREA_GLOBAL, 'role'), 'helper', 'объявленный аргумент → мета корневой')
        texts = self.texts(self.kernel, room.root_id)
        self.assertEqual(len(texts), 2, 'первое сообщение комнаты + задача; лента одна')
        self.assertEqual(strict_yaml.loads(texts[0]), [{'role': 'helper', 'task': 'summarize'}])
        self.assertEqual(texts[1], 'summarize')
        self.assertEqual(self.acts.kernel_get_message_at_atomic(room.root_id, 1).author, room.root_id)
        self.assertEqual(self.acts.kernel_get_child_activities_atomic(self.outer_root), (room_id,))
        await self.wait_for(lambda: any(r.activity_id == room_id for r in self.tools.kernel_get_running_tools_atomic()))
        records = [r for r in self.tools.kernel_get_running_tools_atomic() if r.room_id == self.outer_room]
        self.assertEqual([(r.activity_id, r.tool_name, r.owner) for r in records], [(room_id, 'agent_room', 'tester')],
                         'одна запись на комнату, под именем комнатного тула, владелец — модуль')
        self.assertEqual([(p.kind, p.activity_id, p.root_activity_id) for p in events], [('room', room_id, room.root_id)])

    async def test_tool_room_takes_its_root_from_the_wrapped_call(self):
        async def answer(x):
            return f'the answer to {x}'

        self.register(self.kernel, 'answer', answer, (A('x'),))
        finished = self.collect(self.kernel, TOOL_FINISHED)
        texts = {}
        self.subscribe(self.kernel, TOOL_FINISHED, lambda p: texts.__setitem__(p.activity_id, self.texts(self.kernel, p.activity_id)))
        room_id = self.launch(self.kernel, self.outer_root, 'tool_room', (('tool', ToolLaunchParams('answer', (('x', '1'),))),))
        room = self.acts.kernel_get_activity_atomic(room_id)
        root = self.acts.kernel_get_activity_atomic(room.root_id)
        self.assertIsInstance(root, ToolActivity)
        self.assertEqual((root.tool_name, root.arguments), ('answer', (('x', '1'),)))
        first = self.texts(self.kernel, room.root_id)
        self.assertEqual(strict_yaml.loads(first[0]), [{'tool': 'answer', 'x': 1}], 'нагрузка — вторым документом (первый — одни комментарии)')
        self.assertIn('\n---\n', first[0])
        self.assertTrue(first[1].casefold().startswith('# tool `answer`'), 'следом — первое сообщение корневой')
        await self.wait_gone(self.kernel, room_id)
        self.assertFalse(self.acts.kernel_activity_exists_atomic(root.id))
        self.assertEqual([(p.tool_name, p.outcome) for p in finished if p.room_id == self.outer_room or p.activity_id == root.id],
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
            self.launch(self.kernel, self.outer_root, 'agent_room', (('role', 'r'), ('task', 't'), ('isolation', ISOLATION_PROCESS)))
        with self.assertRaises(IsolationNotSupportedError):
            self.launch(self.kernel, self.outer_root, 'agent_room', (('role', 'r'), ('task', 't'), ('isolation', ISOLATION_CONTAINER)))
        with self.assertRaises(ToolArgumentsError):
            self.launch(self.kernel, self.outer_root, 'agent_room', (('role', 'r'), ('task', 't'), ('isolation', 'moon')))
        self.assertEqual(self.acts.kernel_get_child_activities_atomic(self.outer_root), ())

    async def test_launch_check_holds_the_task_of_an_agent_room(self):
        gate = []

        async def check():
            while not gate:
                await asyncio.sleep(0.01)
            return gate[0]

        room_id = self.launch(self.kernel, self.outer_root, 'agent_room', (('role', 'r'), ('task', 'go')), launch_check=check)
        room = self.acts.kernel_get_activity_atomic(room_id)
        self.assertTrue(room.launch_checked)
        await asyncio.sleep(0.05)
        self.assertEqual(len(self.texts(self.kernel, room.root_id)), 1, 'задача ждёт проверку')
        self.assertEqual(room.root_activity_atomic().meta.get(AREA_GLOBAL, 'role'), 'r', 'роль — сразу')
        gate.append(True)
        await self.wait_for(lambda: len(self.texts(self.kernel, room.root_id)) == 2)
        self.assertEqual(self.texts(self.kernel, room.root_id)[1], 'go')
        self.assertTrue(self.acts.kernel_activity_exists_atomic(room_id))

    async def test_launch_check_refusal_tears_the_agent_room_down(self):
        async def refuse():
            return False

        finished = self.collect(self.kernel, TOOL_FINISHED)
        texts = {}
        self.subscribe(self.kernel, TOOL_FINISHED, lambda p: keep(texts, 'feed', self.texts(self.kernel, p.activity_id)))
        room_id = self.launch(self.kernel, self.outer_root, 'agent_room', (('role', 'r'), ('task', 'go')), launch_check=refuse)
        root_id = self.acts.kernel_get_activity_atomic(room_id).root_id
        await self.wait_gone(self.kernel, room_id)
        self.assertFalse(self.acts.kernel_activity_exists_atomic(root_id), 'снос вместе с корневой')
        payload = [p for p in finished if p.activity_id == room_id][0]
        self.assertEqual((payload.tool_name, payload.outcome), ('agent_room', 'error'))
        self.assertIn('agent_room', texts['feed'][-1])
        self.assertNotIn('go', texts['feed'], 'задача так и не была написана')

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

    async def test_programmatic_door_with_ready_parameters(self):
        events = self.collect(self.kernel, 'after_kernel_create_room_activity_atomic')
        start = (Message((TextChunk('role: helper'),)), Message((TextChunk('task: summarize'),)))
        with as_module('tester'):
            room_id = self.acts.kernel_create_room_activity_atomic(
                None, 'agent_room', RoomLaunchParams(AgentActivityParams(start_messages=start)))
        room = self.acts.kernel_get_activity_atomic(room_id)
        self.assertIsNone(room.emitter_id)
        self.assertEqual((room.tool_name, room.tool_owner, room.arguments), ('agent_room', 'tester', (('isolation', 'local'),)))
        texts = self.texts(self.kernel, room.root_id)
        self.assertEqual(strict_yaml.loads(texts[0]), [{'isolation': 'local'}])
        self.assertEqual(texts[1:], ['role: helper', 'task: summarize'])
        self.assertEqual(self.acts.kernel_get_message_at_atomic(room.root_id, 1).author, room.root_id)
        self.register(self.kernel, 'noop')
        with as_module('tester'):
            nested = self.acts.kernel_create_room_activity_atomic(
                self.outer_root, 'tool_room', RoomLaunchParams(ToolLaunchParams('noop', start_messages=(Message((TextChunk('hint'),)),))))
        root = self.acts.kernel_get_activity_atomic(nested).root_id
        nested_texts = self.texts(self.kernel, root)
        self.assertEqual(strict_yaml.loads(nested_texts[0]), [{'isolation': 'local'}, {'tool': 'noop'}])
        self.assertTrue(nested_texts[1].startswith('# '), 'первое сообщение корневой')
        self.assertEqual(nested_texts[2], 'hint')
        self.assertEqual([p.activity_id for p in events], [room_id, nested])
        with as_module('tester'), self.assertRaises(ActivityParamsError):
            self.acts.kernel_create_room_activity_atomic(None, 'noop', RoomLaunchParams(AgentActivityParams()))
        with as_module('tester'), self.assertRaises(ToolNotFoundError):
            self.acts.kernel_create_room_activity_atomic(None, 'nope', RoomLaunchParams(AgentActivityParams()))
        with as_module('tester'), self.assertRaises(IsolationNotSupportedError):
            self.acts.kernel_create_room_activity_atomic(None, 'agent_room', RoomLaunchParams(AgentActivityParams(),
                                                                                              isolation=ISOLATION_PROCESS))
        with as_activity('tester', self.outer_root, self.outer_room), self.assertRaises(ActivityParamsError):
            self.acts.kernel_create_room_activity_atomic(None, 'agent_room', RoomLaunchParams(AgentActivityParams()))
        with as_module('tester'):
            self.acts.kernel_delete_room_long_atomic(room_id)
            self.acts.kernel_delete_room_long_atomic(nested)

    async def test_timeout_of_a_room_tool_tears_the_room_down(self):
        self.register_room(self.kernel, 'short_room', AGENT_ROOT, AGENT_ARGUMENTS, default_timeout=1)
        finished = self.collect(self.kernel, TOOL_FINISHED)
        room_id = self.launch(self.kernel, self.outer_root, 'short_room', (('role', 'r'), ('task', 't')))
        root_id = self.acts.kernel_get_activity_atomic(room_id).root_id
        await self.wait_gone(self.kernel, room_id, seconds=5)
        self.assertFalse(self.acts.kernel_activity_exists_atomic(root_id))
        payload = [p for p in finished if p.activity_id == room_id][0]
        self.assertEqual((payload.outcome, payload.stop_reason), ('stopped', 'timeout'))
