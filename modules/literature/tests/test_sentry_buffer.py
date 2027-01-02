# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock

from kernel.entities.chunks import BinaryChunk
from modules.literature import main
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
                ctx = Mock()
                ctx.kernel_dump_yaml_non_atomic.return_value = 'encoded'
                self.assertEqual(await scan_style(ctx, [chunk], 'ru'), 'encoded')
                ctx.kernel_dump_yaml_non_atomic.assert_called_once()
                result = ctx.kernel_dump_yaml_non_atomic.call_args.args[0]
                self.assertEqual(result['lines'], 2)
                self.assertGreater(result['matched'], 0)
                chunk.read_all_async.assert_awaited_once_with(limit=LIMIT)

    async def test_registered_and_restored_calls_use_their_own_context(self):
        data = '— Не пророчество.\n\nИнструкция.'.encode()
        chunk = Mock(spec=BinaryChunk, size=len(data))
        chunk.read_all_async = AsyncMock(return_value=data)
        args = dict(manuscript=[chunk], language='ru')
        first, second = Mock(), Mock()
        main.init(first)
        body = next(c.kwargs['body'] for c in first.kernel_register_tool_atomic.call_args_list
                    if c.kwargs['name'] == 'fiction_scan_style')
        self.assertIs(await body(**args), first.kernel_dump_yaml_non_atomic.return_value)
        restart = main.restore_tool_state(second, Mock(tool_name='fiction_scan_style', arguments=args), None, [], None)
        self.assertIs(await restart(), second.kernel_dump_yaml_non_atomic.return_value)
        original = first.kernel_dump_yaml_non_atomic.call_args.args[0]
        self.assertEqual(second.kernel_dump_yaml_non_atomic.call_args.args[0], original)
        self.assertEqual(original['examples'][0][2], data.decode())
        self.assertEqual(original['matched'], 1)
        self.assertEqual(original['groups'], {'contrast': 1})

    async def test_invalid_inputs_remain_short_tool_errors(self):
        ctx = Mock()
        self.assertIn('ru, en', await scan_style(ctx, [], 'fr'))
        self.assertIn('one UTF-8', await scan_style(ctx, [], 'ru'))
        chunk = Mock(spec=BinaryChunk, size=LIMIT + 1)
        chunk.read_all_async = AsyncMock(return_value=b'\xff')
        self.assertIn('256 KiB', await scan_style(ctx, [chunk], 'en'))
        chunk.read_all_async.assert_not_awaited()
        chunk.size = 1
        self.assertIn('UTF-8', await scan_style(ctx, [chunk], 'en'))
        chunk.read_all_async.return_value = b'\0'
        self.assertIn('plain text', await scan_style(ctx, [chunk], 'en'))
        ctx.kernel_dump_yaml_non_atomic.assert_not_called()
