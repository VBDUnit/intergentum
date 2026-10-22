# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейты сообщения (ТЗ 2.3 §2.4; арх модуля §4 шаг 0, §15 «инвариант реакции»): недописанный ответ модели не
сканируется, обработка — по переходу `inference.token_receiving` true→false и только один раз; доп-автор из
`who_can_launch_tools` звать может, чужой — нет."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from tests.stand.recognizer._support import RecognizerStandCase, TESTER, as_module

READ = '<tool_call>{"name": "read_file", "arguments": {"path": "a.txt"}}</tool_call>'
RECEIVING = 'inference.token_receiving'


class GatesCase(RecognizerStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.register_tool('read_file')
        self.agent_id = self.agent()
        self.right(self.agent_id, 'read_file')

    def answers(self):
        return [m for m in self.feed(self.agent_id) if self.meta_of(m).get('answer') is True]

    def live(self, message_id):
        return self.acts.kernel_get_message_atomic(self.agent_id, message_id)


class StreamTest(GatesCase):
    def streamed(self):
        """Ответ модели в стриме: флаг ставит инференс, текст уже целиком (как бывает к концу генерации)."""
        message = Message((TextChunk(READ),), author=self.agent_id)
        with as_module('inference'):
            message.meta.set(AREA_SEMILOCAL, RECEIVING, True)
            return self.acts.kernel_add_message_atomic(self.agent_id, message)

    def flip(self, message_id, value):
        with as_module('inference'):
            self.live(message_id).meta.set(AREA_SEMILOCAL, RECEIVING, value)

    def test_streaming_message_waits_for_the_flag(self):
        message_id = self.streamed()
        self.assertEqual(self.answers(), [])
        self.assertFalse(self.live(message_id).meta.find_visible('recognizer.scanned')[0])
        self.flip(message_id, False)
        self.assertEqual(len(self.answers()), 1, 'переход true→false — время разбора')

    def test_flip_is_handled_once(self):
        message_id = self.streamed()
        self.flip(message_id, False)
        self.flip(message_id, True)
        self.flip(message_id, False)
        self.assertEqual(len(self.answers()), 1, 'отсканированное второй раз не сканируется')

    def test_other_meta_change_is_not_a_flip(self):
        message_id = self.streamed()
        with as_module(TESTER):
            self.live(message_id).meta.set(AREA_GLOBAL, 'note', 1)
        self.assertEqual(self.answers(), [])


class ExtraAuthorTest(GatesCase):
    def test_listed_author_may_call(self):
        self.say(self.agent_id, 'делегирование', author=self.root,
                 meta=((AREA_GLOBAL, 'who_can_launch_tools', self.root.value),))
        self.say(self.agent_id, READ, author=self.root)
        self.assertEqual(len(self.answers()), 1)
        self.assertNotIn('recognizer.refused', self.meta_of(self.answers()[0]))

    def test_list_through_semicolons(self):
        self.say(self.agent_id, 'делегирование', author=self.root,
                 meta=((AREA_GLOBAL, 'who_can_launch_tools', 'act_x; ' + self.root.value),))
        self.say(self.agent_id, READ, author=self.root)
        self.assertEqual(len(self.answers()), 1)

    def test_unlisted_author_may_not(self):
        self.say(self.agent_id, 'делегирование', author=self.root,
                 meta=((AREA_GLOBAL, 'who_can_launch_tools', 'act_somebody_else'),))
        message_id = self.say(self.agent_id, READ, author=self.root)
        self.assertEqual(self.answers(), [])
        self.assertEqual(self.live(message_id).meta.find_visible('recognizer.scanned'), (True, True))
