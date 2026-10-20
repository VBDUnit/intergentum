# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Секреты вызова тула на каждом уровне цепочки (арх 044 §5а): запись активности и первое сообщение инструментальной
активности заглушает ядро. Текст вызова — генератор `kernel_generate_tool_call_text_atomic`, его тесты —
`test_tool_call_text.py` (ТЗ `TZ_kernel_tool_call_text`)."""

from kernel.entities.activity import ToolLaunchParams
from kernel.entities.chunks import TextChunk
from tests.contract.kernel.tools_manager._support import A, ToolsContractCase

class SecretsAtEveryLevelTest(ToolsContractCase):
    """Запись активности и первое сообщение инструментальной активности заглушает ядро по регистрации тула каждого
    уровня; имя аргумента — без регистра, как при проверке схемы."""

    def setUp(self):
        super().setUp()
        self.kernel = self.make_tools_kernel()
        self.tools = self.kernel.tools
        self.register(self.kernel, 'login', arguments=(A('user'), A('password', secret=True)))
        self.register(self.kernel, 'run_in_background', wraps_next_call=True)
        self.register(self.kernel, 'retry', wraps_next_call=True)
        _room, self.root = self.room(self.kernel)

    def test_record_masking_covers_a_chain(self):
        inner = ToolLaunchParams('login', (('user', 'bob'), ('password', 'pw0509')))
        outer = ToolLaunchParams('retry', (('tool', inner),))
        tool = self.tools.resolve_for_launch('run_in_background')
        masked = self.tools.masked_arguments(tool, (('tool', outer),))
        self.assertNotIn('pw0509', repr(masked))

    def test_first_message_masks_the_payload(self):
        payload = ToolLaunchParams('login', (('user', 'bob'), ('Password', 'pw1905')))
        tool_id = self.launch(self.kernel, self.root, 'run_in_background', (('tool', payload),))
        acts = self.kernel.activities
        first = acts.kernel_get_feed_snapshot_non_atomic(tool_id).messages[0]
        self.assertNotIn('pw1905', ''.join(chunk.text for chunk in first.chunks if isinstance(chunk, TextChunk)))
