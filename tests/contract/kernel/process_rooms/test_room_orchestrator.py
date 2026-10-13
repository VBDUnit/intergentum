# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 4.10 (вердикт 2.9): удалённую комнату оркеструет подсистема комнат — проверка изоляции, заказ
ребёнку, тело, снос плана; менеджер активностей строит только оболочку и знает оркестратора по шву, который
подсистема комнат подключает при старте и снимает при остановке."""
from kernel.activities.errors import ActivityParamsError
from kernel.entities.activity import ToolLaunchParams
from kernel.launch_config import LaunchConfiguration
from tests.contract.kernel.process_rooms._support import ChannelsContractCase, as_module
from tests.contract.kernel.tools_manager._support import A


class _Recorder:
    """Оркестратор-наблюдатель поверх настоящего: записывает, что у него просили."""

    def __init__(self, real):
        self.real = real
        self.calls = []

    def __getattr__(self, name):
        target = getattr(self.real, name)

        def call(*args, **kwargs):
            self.calls.append(name)
            return target(*args, **kwargs)
        return call


class RoomOrchestratorTest(ChannelsContractCase):
    def _parent(self):
        kernel, _ = self.make_channels_kernel(launch=LaunchConfiguration.parse(['--root_room=channel']))
        self.register(kernel, 'child_root', arguments=(A('x', optional=True),))
        return kernel, None

    def _process_room(self, kernel):
        with as_module('tester'):
            return kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('child_root', ()), 'process')

    def test_rooms_subsystem_orchestrates_the_remote_room(self):
        kernel, _ = self._parent()
        recorder = _Recorder(kernel.rooms)
        kernel.activities.attach_remote_rooms(recorder)
        self.addCleanup(kernel.activities.attach_remote_rooms, kernel.rooms)
        room_id = self._process_room(kernel)
        self.assertEqual(recorder.calls[:2], ['check_isolation_available', 'plan_remote_room'],
                         'проверка изоляции и заказ — у подсистемы комнат (тело — её же, зовётся записью исполнения)')
        with as_module('tester'):
            kernel.activities.kernel_delete_room_long_atomic(room_id)
        self.assertIn('on_room_deleted', recorder.calls)

    def test_without_rooms_subsystem_a_remote_room_is_a_clear_refusal(self):
        kernel, _ = self._parent()
        kernel.activities.attach_remote_rooms(None)
        self.addCleanup(kernel.activities.attach_remote_rooms, kernel.rooms)
        with self.assertRaises(ActivityParamsError) as caught:
            self._process_room(kernel)
        self.assertIn('подсистема комнат не подключена', str(caught.exception))
