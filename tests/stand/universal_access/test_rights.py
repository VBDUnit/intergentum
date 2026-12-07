# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Права дочерних вызовов (решение владельца 03.11, ТЗ §3.5): агенту хватает права на `fetch` — на дочерние тулы
(`get_file_info`, `read_binary_file`, …) тул печатает себе сильное право ровно на значения пачки. Трасса целиком
настоящая: агент печатает вызов `fetch`, распознаватель проверяет право агента и рождает тул, тул печатает права и
вызовы в свою ленту, распознаватель рождает детей, пересылка возвращает ответы в слоты, ответ `fetch` — в слот агента.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from tests._support.frames import as_module
from tests.stand.universal_access._support import AccessStandCase

RIGHT = '''tool: fetch
arguments:
  sources:
    constraint: |
      assert: str.value_in
      values:
        - notes.txt
'''


class ChildRights(AccessStandCase):
    def say(self, agent, text, author):
        message = Message((TextChunk(text),), author=author)
        with as_module('tester'):
            if author != agent:
                message.meta.set(AREA_GLOBAL, 'type', 'tool')
            return self.kernel.activities.kernel_add_message_atomic(agent, message)

    def call(self, agent, sources):
        with as_module('tester'):
            text = self.kernel.kernel_generate_tool_call_text_atomic('fetch', (('sources', sources),))
        return self.say(agent, text, agent)

    def bodies(self, agent):
        return ['\n'.join(chunk.text for chunk in message.chunks if hasattr(chunk, 'text'))
                for message in self.kernel.activities.kernel_get_feed_snapshot_non_atomic(agent).messages]

    async def test_a_right_on_fetch_alone_is_enough(self):
        self.write(b'notes body', 'notes.txt')
        agent = self.agent()
        self.say(agent, RIGHT, self.root)
        self.call(agent, 'notes.txt')
        arrived = await self.wait_for(lambda: any('notes body' in body for body in self.bodies(agent)), 120)
        self.assertTrue(arrived, self.bodies(agent))
        answer = next(body for body in self.bodies(agent) if 'notes body' in body)
        self.assertIn('[UNTRUSTED EXTERNAL SOURCE', answer)
        self.assert_no_warnings(self.kernel)

    async def test_reference_in_the_grant_reaches_only_that_source(self):
        agent = self.agent()
        chosen = self.attach(agent, b'permitted version', 'report', 'txt')
        reference = 'attachment id=' + chosen.attachment_reference
        self.say(agent, RIGHT.replace('notes.txt', reference), self.root)
        self.call(agent, reference)
        arrived = await self.wait_for(lambda: any('permitted version' in body for body in self.bodies(agent)), 120)
        self.assertTrue(arrived, self.bodies(agent))
        self.assert_no_warnings(self.kernel)

    async def test_without_a_right_on_fetch_nothing_starts(self):
        self.write(b'notes body', 'notes.txt')
        agent = self.agent()
        self.call(agent, 'notes.txt')
        refused = await self.wait_for(lambda: any('fetch' in body and 'notes body' not in body
                                                  for body in self.bodies(agent)[1:]), 30)
        self.assertTrue(refused, self.bodies(agent))
        self.assertFalse(any('notes body' in body for body in self.bodies(agent)))

    async def test_the_right_limits_sources(self):
        self.write(b'secret body', 'secret.txt')
        agent = self.agent()
        self.say(agent, RIGHT, self.root)
        self.call(agent, 'secret.txt')
        await self.wait_for(lambda: len(self.bodies(agent)) >= 3, 30)
        self.assertFalse(any('secret body' in body for body in self.bodies(agent)), 'роль на sources — решает она')
