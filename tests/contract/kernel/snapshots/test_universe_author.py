# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Служебный автор `universe` переживает снимок (письмо канонической сессии 26.10, п.4–5): сообщение, положенное дверью
`kernel_add_universe_message_atomic`, после захвата и загрузки замещением лежит в ленте с тем же автором — загрузку
ведёт ядро, запрет «модуль не ставит universe» её не касается."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message, ServiceAuthor
from tests.contract.kernel.snapshots._support import SnapshotsAsyncContractCase, as_module


class UniverseSnapshotTest(SnapshotsAsyncContractCase):
    async def test_author_round_trips(self):
        kernel = self.make_snapshot_kernel()
        _room_id, root_id = self.room(kernel)
        with as_module('tester'):
            added = kernel.activities.kernel_add_universe_message_atomic(root_id, Message((TextChunk('право'),)))
        frame = self.snapshot_i(kernel)
        self.add(kernel, root_id, 'после снимка')
        await self.load_world(kernel, frame)
        feed = kernel.activities.kernel_get_feed_messages_non_atomic(root_id)
        self.assertEqual([item.id for item in feed], [added])
        self.assertIs(feed[0].author, ServiceAuthor.UNIVERSE)
        self.assert_no_warnings(kernel)
