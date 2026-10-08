# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.14 §4 п.7 (§1 п.10): флаги режимов изоляции при регистрации комнатного тула — хотя бы один; выбор режима при
вызове — указанный и разрешённый, иначе отказ до мутации; не указанный — первый разрешённый; разрешённый, но
недоступный в среде — `IsolationNotSupportedError`, без перехода к следующему."""
from kernel.activities import IsolationNotSupportedError
from kernel.entities.activity import AgentActivityParams, ToolLaunchParams
from kernel.tools import RoomAgentRootCreateParameters, ToolArgumentsError, ToolRegistrationError
from tests.contract.kernel.process_rooms._support import ChannelsContractCase, as_module
from tests.contract.kernel.tools_manager._support import A, DESCRIPTION


def configure(agent, **arguments):
    return True


class IsolationFlagsTest(ChannelsContractCase):
    def _register(self, kernel, name, **flags):
        root = RoomAgentRootCreateParameters(configure, isolation_argument='isolation', **flags)
        with as_module('rooms_owner'):
            return kernel.tools.kernel_register_agent_room_tool_atomic(
                name, DESCRIPTION, (A('isolation', optional=True),), root, default_timeout=0)

    def _call(self, kernel, name, isolation=None):
        room = self.room(kernel)[0]
        arguments = (('isolation', isolation),) if isolation is not None else ()
        with as_module('caller'):
            return kernel.activities.kernel_create_tool_activity_atomic(room, ToolLaunchParams(name, arguments))

    def test_all_three_false_is_refused_at_registration(self):
        kernel, _ = self.make_channels_kernel()
        with self.assertRaises(ToolRegistrationError):
            self._register(kernel, 'nowhere_room', allow_local=False, allow_process=False, allow_container=False)

    def test_defaults_keep_todays_behaviour_local_only(self):
        kernel, _ = self.make_channels_kernel()
        self._register(kernel, 'plain_room')
        root = kernel.tools.kernel_get_tool_info_atomic('plain_room').root
        self.assertEqual((root.allow_local, root.allow_process, root.allow_container), (True, False, False))
        room_id = self._call(kernel, 'plain_room')
        self.assertEqual(kernel.activities.kernel_get_activity_atomic(room_id).isolation, 'local')

    def test_unspecified_mode_takes_the_first_allowed(self):
        kernel, _ = self.make_channels_kernel()
        self._register(kernel, 'both_room', allow_local=True, allow_process=True)
        room_id = self._call(kernel, 'both_room')
        self.assertEqual(kernel.activities.kernel_get_activity_atomic(room_id).isolation, 'local')

    def test_specified_but_forbidden_is_refused_before_any_mutation(self):
        kernel, _ = self.make_channels_kernel()
        self._register(kernel, 'local_room')
        room = self.room(kernel)[0]
        before = kernel.activities.kernel_get_child_activities_atomic(room)
        with as_module('caller'), self.assertRaises(ToolArgumentsError):
            kernel.activities.kernel_create_tool_activity_atomic(
                room, ToolLaunchParams('local_room', (('isolation', 'process'),)))
        self.assertEqual(kernel.activities.kernel_get_child_activities_atomic(room), before)

    def test_allowed_but_unavailable_does_not_fall_through(self):
        kernel, _ = self.make_channels_kernel()                         # конфигурации запуска нет — процесс не родить
        self._register(kernel, 'process_room', allow_local=False, allow_process=True, allow_container=True)
        with self.assertRaises(IsolationNotSupportedError) as caught:
            self._call(kernel, 'process_room')
        self.assertIn('process', str(caught.exception), 'отказ называет выбранный режим, а не следующий')
        self._register(kernel, 'container_room', allow_local=False, allow_container=True)
        with self.assertRaises(IsolationNotSupportedError) as caught:
            self._call(kernel, 'container_room')
        self.assertIn('container', str(caught.exception))

    def test_program_doors_default_to_local(self):
        kernel, _ = self.make_channels_kernel()
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_agent_room_atomic(None, AgentActivityParams())
        self.assertEqual(kernel.activities.kernel_get_activity_atomic(room_id).isolation, 'local')
