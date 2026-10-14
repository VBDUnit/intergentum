# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15е §3 п.12, контейнерный стенд (пробная ветка, включающая `container_enabled` у себя; 030 §4.3): мир внутри
контейнера докладывает корню о себе через стенку, адресный запрос ему доходит и ответ возвращается, запрос дереву
собирает его ответ. Демона докера или образа нет — пропуск с причиной (`docker_reason`). Остановка контейнера сигналом
`SIGSTOP` здесь не проверяется: процесс внутри чужого пространства процессов недоступен, а случай «ответа нет к
дедлайну» тот же, что у стенда трёх уровней процессов (`test_requests_tree_stand.py`)."""
from kernel.channels.errors import ReplyError
from kernel.channels.kinds import SCOPE_TREE, SCOPE_WORLD
from kernel.entities.activity import ToolLaunchParams
from kernel.snapshots.facts import PROCESSES_REQUEST
from tests.stand.bootstrap._support import CHILD_DEADLINE, BootstrapStandCase, docker_reason
from tests.stand.process_rooms._support import as_module, text, wait_until_async


class RequestsContainerStandTest(BootstrapStandCase):
    def setUp(self):
        super().setUp()
        reason = docker_reason()
        if reason is not None:
            self.skipTest(reason)

    async def test_a_request_to_the_world_inside_a_container_crosses_the_wall_and_back(self):
        kernel = await self.parent_kernel(container_enabled=True)
        own = kernel.channels.world_identity
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('boot_echo'), 'container')
        self.assertTrue(await wait_until_async(lambda: len(kernel.channels.subtree()) == 2, CHILD_DEADLINE),
                        'доклад мира из контейнера дошёл до корня через стенку')
        (world,) = kernel.channels.subtree() - {own}
        addressed = await kernel.channels.kernel_request_async(PROCESSES_REQUEST, scope=SCOPE_WORLD, target=world,
                                                               deadline=CHILD_DEADLINE)
        self.assertEqual((tuple(addressed.replies), addressed.missing, addressed.pending), ((world,), (), 0))
        listing = addressed.replies[world]
        self.assertNotIsInstance(listing, ReplyError, listing)
        self.assertTrue(listing, 'контейнер ответил перечнем своих процессов: хотя бы он сам')
        tree = await kernel.channels.kernel_request_async(PROCESSES_REQUEST, scope=SCOPE_TREE, deadline=CHILD_DEADLINE)
        self.assertEqual((tuple(tree.replies), tree.missing, tree.pending), ((world,), (), 0))
        with as_module('tester'):
            kernel.activities.kernel_add_message_atomic(room_id, text('стоп'))
        await self.gone(kernel, room_id)
        self.assertEqual(kernel.rooms.exit_code_of(room_id), 0)
        self.assert_no_warnings(kernel)
