# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дамп утверждений (письмо головной сессии 02.11): выключен — файла нет; включён — markdown со всеми утверждениями
ядра и INFO с путём и числом."""
import os

from tests.stand.recorder._support import RecorderStandCase


class AssertionsDumpTest(RecorderStandCase):
    def path(self):
        return os.path.join(self.work, 'assertions.md')

    async def test_off_by_default_writes_nothing(self):
        self.assertFalse(self.state.SETTINGS.debug.assertions_dump)
        self.assertIsNone(await self.module('assertions_dump').dump())
        self.assertFalse(os.path.exists(self.path()))

    async def test_dump_lists_every_assertion(self):
        settings = self.state.SETTINGS
        settings.debug.assertions_dump = True
        try:
            path = await self.module('assertions_dump').dump()
        finally:
            settings.debug.assertions_dump = False
        self.assertEqual(path, self.path())
        with open(path, encoding='utf-8') as file:
            text = file.read()
        assertions = self.kernel.rules.kernel_get_assertions_atomic()
        self.assertTrue(assertions)
        self.assertIn(f'Всего: {len(assertions)}.', text)
        for item in assertions:
            self.assertIn(f'## `{item.name}`', text)
        dumped = self.notifications(self.kernel, code='recorder.assertions_dumped')
        self.assertEqual(len(dumped), 1)
        self.assertEqual(dumped[0].payload['count'], len(assertions))
        self.assertFalse(self.notifications(self.kernel, code='recorder.assertions_dump_failed'))
