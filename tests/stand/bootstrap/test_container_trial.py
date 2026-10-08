# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.14 §4 п.12 (§1 п.15; 030 §4.3): пробная ветка контейнерной комнаты на настоящем докере — цепочка «запуск —
`launch_params` — перекачка — завершение» изнутри контейнера проходит так же, как у процесса; у контейнера своё
хранилище глобальных: начальный слепок применён, изменение доезжает волной в обе стороны. Для пользователей режим
`container` выключен настройкой (`container_enabled`) — стенд включает его у себя. Демона нет — пропуск с причиной.
Наборы модулей — внутри корня системы (`tests/_out/`): контейнер видит только примонтированный корень."""
import subprocess

from kernel.entities.activity import ToolLaunchParams
from kernel.launch_config import LaunchConfiguration
from kernel.tools.model import OUTCOME_VOID
from tests.stand.bootstrap._support import CHILD_DEADLINE, BootstrapStandCase
from tests.stand.process_rooms._support import as_module, wait_until_async



def _docker_reason():
    """`None` — демон отвечает и образ есть; иначе — причина пропуска."""
    try:
        info = subprocess.run(('docker', 'info'), capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as error:
        return f'docker недоступен: {error}'
    if info.returncode != 0:
        return 'демон docker не отвечает (docker info)'
    image = subprocess.run(('docker', 'image', 'inspect', 'python:3.13-slim'), capture_output=True, timeout=20)
    if image.returncode != 0:
        return 'нет образа python:3.13-slim (docker pull python:3.13-slim)'
    return None


class ContainerTrialTest(BootstrapStandCase):
    def setUp(self):
        super().setUp()
        reason = _docker_reason()
        if reason is not None:
            self.skipTest(reason)

    def _parent(self):
        return self.parent_kernel(container_enabled=True)

    def _room(self, kernel, params):
        with as_module('tester'):
            return kernel.activities.kernel_create_tool_room_atomic(None, params, 'container')

    async def test_tool_root_inside_a_container_answers_like_a_process(self):
        kernel = self._parent()
        outcomes = self.finished(kernel)
        logs = self.mirror_log(kernel)
        room_id = self._room(kernel, ToolLaunchParams('boot_answer', (('text', 'из контейнера'),)))
        log = logs[room_id]
        await self.gone(kernel, room_id)
        self.assertIn('ответ: из контейнера', log)
        self.assertEqual(outcomes[room_id][0], OUTCOME_VOID)
        self.assertEqual(kernel.rooms.exit_code_of(room_id), 0)

    async def test_initial_snapshot_reaches_the_container_store(self):
        kernel = self._parent()
        with as_module('tester'):
            kernel.globals.kernel_global_set_atomic('before_container', 'есть')
        logs = self.mirror_log(kernel)
        room_id = self._room(kernel, ToolLaunchParams('boot_wait_global', (('name', 'before_container'),)))
        log = logs[room_id]
        await self.gone(kernel, room_id)
        self.assertIn('глобальная: есть', log, 'начальный слепок применён в своём хранилище контейнера')

    async def test_mirror_waves_cross_the_container_wall_both_ways(self):
        kernel = self._parent()
        logs = self.mirror_log(kernel)
        room_id = self._room(kernel, ToolLaunchParams('boot_wait_global', (('name', 'after_start'),)))
        log = logs[room_id]
        self.assertTrue(await wait_until_async(lambda: kernel.rooms.channel_of(room_id) is not None, CHILD_DEADLINE))
        with as_module('tester'):
            kernel.globals.kernel_global_set_atomic('after_start', 'вниз')
        await self.gone(kernel, room_id)
        self.assertIn('глобальная: вниз', log, 'изменение родителя доехало волной в контейнер')
        up = self._room(kernel, ToolLaunchParams('boot_write_global', (('name', 'from_container'), ('value', 'вверх'))))
        await self.gone(kernel, up)
        self.assertTrue(await wait_until_async(
            lambda: kernel.globals.kernel_global_try_get_atomic('from_container') == (True, 'вверх'), CHILD_DEADLINE),
            'изменение контейнера доехало волной к родителю')

    async def test_for_users_the_container_mode_is_refused(self):
        from kernel.activities.errors import IsolationNotSupportedError
        kernel, _ = self.make_channels_kernel(launch=LaunchConfiguration.parse([]))
        with as_module('tester'):
            with self.assertRaises(IsolationNotSupportedError):
                kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('boot_answer'), 'container')
