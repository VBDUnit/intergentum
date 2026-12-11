# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import json
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock

from kernel.entities.chunks import BinaryChunk
from modules.literature.sentry import LIMIT, scan_style


class ScanAttachmentTest(IsolatedAsyncioTestCase):
    async def test_utf8_buffer_with_bom(self):
        text = '# Title\nНе пророчество. Инструкция.'
        data = text.encode('utf-8-sig')
        for body in (memoryview(data), data):
            with self.subTest(buffer=type(body).__name__):
                chunk = Mock(spec=BinaryChunk)
                chunk.size = len(data)
                chunk.read_all_async = AsyncMock(return_value=body)
                result = json.loads(await scan_style([chunk], 'ru'))
                self.assertEqual(result['lines'], 2)
                self.assertGreater(result['matched'], 0)
                chunk.read_all_async.assert_awaited_once_with(limit=LIMIT)
