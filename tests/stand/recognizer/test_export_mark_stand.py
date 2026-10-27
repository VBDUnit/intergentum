# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Метка `export` сообщению вызова (концепт 044 «Вокруг простых тулов», реестр 120 `export` / `auto_export_mark`, арх
модуля §15; письмо сессии mcp_tools 26.10): распознаватель ставит сообщению вызова `export` = метки `auto_export_mark`
тула — при успешном запуске (отказанный вызов наружу ничего не отдал); метки нескольких вызовов одного сообщения и уже
стоявшие объединяются без повторов; тул без `auto_export_mark` — метки нет."""
from kernel.entities.meta import AREA_GLOBAL
from tests.stand.recognizer._support import RecognizerStandCase

CALL = '<tool_call>{{"name": "{name}", "arguments": {{"path": "a.txt"}}}}</tool_call>'


def call(name):
    return CALL.format(name=name)


class ExportMarkTest(RecognizerStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.register_tool('upload', meta=(('auto_export_mark', ['net']),))
        self.register_tool('spawn', meta=(('auto_export_mark', ['proc', 'net']),))
        self.register_tool('local_read')
        self.agent_id = self.agent()

    def export_of(self, message_id):
        message = self.acts.kernel_get_message_atomic(self.agent_id, message_id)
        found, value = message.meta.try_get(AREA_GLOBAL, 'export')
        return tuple(value) if found else None

    async def test_launched_call_gets_the_export_mark(self):
        self.right(self.agent_id, 'upload')
        self.assertEqual(self.export_of(self.say(self.agent_id, call('upload'))), ('net',))

    async def test_marks_of_several_calls_and_existing_ones_are_merged(self):
        for tool in ('upload', 'spawn'):
            self.right(self.agent_id, tool)
        message = self.say(self.agent_id, call('upload') + '\n' + call('spawn'),
                           meta=((AREA_GLOBAL, 'export', ['clipboard']),))
        self.assertEqual(self.export_of(message), ('clipboard', 'net', 'proc'))

    async def test_refused_call_exports_nothing(self):
        self.assertIsNone(self.export_of(self.say(self.agent_id, call('upload'))), 'права нет — вызова не было')

    async def test_tool_without_the_mark_exports_nothing(self):
        self.right(self.agent_id, 'local_read')
        self.assertIsNone(self.export_of(self.say(self.agent_id, call('local_read'))))
