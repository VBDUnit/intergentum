# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичная функция `recognizer_parse_right(message)` (ТЗ 2.5 §5; решение архитектора 22.10: разбор права — зона
распознавателя, формат — его приложение): живое сообщение-право или его снимок → `tool`, запрет, слабость (метой),
`description` тула, «имя аргумента → описание», «имя аргумента → {constraint, uses}» — текст дерева как в праве (для
Grant-API ролей, решение архитектора 27.10); не право (нет `type=tool`, нет шапки, битый текст) — `None`. Деревья
наружу не отдаются. Класс — неатомарная синхронная; разбор — тем же кешем «id сообщения + поколение», что у проверок."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.modules import FUNCTION_NON_ATOMIC
from tests.stand.recognizer._support import TESTER, RecognizerStandCase, as_module

MODULE = 'recognizer'
RIGHT = '''tool: read_file
description: |-
  Read a file.
taboo_kept:
  - untrusted
arguments:
  path:
    description: |-
      Where to read.
    constraint: |
      assert: const.true
'''


class ParseRightTest(RecognizerStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.register_tool('read_file', group='files', required=False)
        self.agent_id = self.agent()

    def parse(self, message):
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_non_atomic(MODULE, 'recognizer_parse_right', message)

    def message(self, message_id):
        return self.acts.kernel_get_message_atomic(self.agent_id, message_id)

    def put(self, text, *, extended=False, typed=True):
        meta = [('global', 'type', 'tool')] if typed else []
        if extended:
            meta.append(('global', 'extended_tool', True))
        return self.message(self.say(self.agent_id, text, author=self.root, meta=meta))

    async def test_right(self):
        parsed = self.parse(self.put(RIGHT))
        self.assertEqual(parsed, {'tool': 'read_file', 'deny': False, 'extended': False, 'description': 'Read a file.',
                                  'arguments': {'path': 'Where to read.'},
                                  'constraints': {'path': {'constraint': 'assert: const.true\n', 'uses': ()}}})

    async def test_snapshot_message_is_accepted(self):
        message = self.put(RIGHT, extended=True)
        snapshot = self.acts.kernel_get_feed_snapshot_non_atomic(self.agent_id).messages[-1]
        self.assertEqual(self.parse(snapshot), dict(self.parse(message)))
        self.assertIs(self.parse(snapshot)['extended'], True)

    async def test_deny(self):
        self.assertEqual(self.parse(self.put('tool: read_file\ndeny: true\n')),
                         {'tool': 'read_file', 'deny': True, 'extended': False, 'description': '', 'arguments': {},
                          'constraints': {}})

    async def test_not_a_right(self):
        self.assertIsNone(self.parse(self.put(RIGHT, typed=False)), 'нет type=tool')
        self.assertIsNone(self.parse(self.put('just words')), 'нет шапки tool')
        self.assertIsNone(self.parse(self.put('tool: read_file\narguments: [broken]\n')), 'битый текст')
        self.assertIsNone(self.parse(Message((TextChunk(RIGHT),))), 'свободное сообщение без меты')

    async def test_free_message_right(self):
        """Свободное сообщение (набор роли до установки) — вне ленты оно неизменно, разбор тот же."""
        message = Message((TextChunk(RIGHT),))
        with as_module(TESTER):
            message.meta.set('global', 'type', 'tool')
        self.assertEqual(self.parse(message)['arguments'], {'path': 'Where to read.'})

    async def test_class(self):
        functions = {item.name: item for item in self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)}
        self.assertEqual(functions['recognizer_parse_right'].function_class, FUNCTION_NON_ATOMIC)
