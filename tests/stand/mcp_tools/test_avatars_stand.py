# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Аватары MCP-тулов на эталонном сервере stdio (арх §7; ТЗ модуля §4.1, §5): подъём по «все модули загружены»,
рукопожатие и опрос, регистрация с паспортом (группа, внешнее взаимодействие, таймаут, мета, метки потоков),
аргументы из схемы, вызов, ответ блоками, ошибки сервера текстом, отмена."""
import json

from tests.stand.mcp_tools._support import McpStandCase, server_entry


class AvatarsTest(McpStandCase):
    def servers(self):
        return {'ref': server_entry('--log', self.log_path())}

    async def test_registration_passport(self):
        info = self.tool('echo')
        self.assertEqual(info.group, 'reference', 'группа — имя сервера из рукопожатия')
        self.assertTrue(info.external)
        self.assertTrue(info.required, 'по умолчанию обязательны')
        self.assertEqual(info.default_timeout, 60)
        self.assertEqual(info.describe('en'), 'Echo the text back.')
        meta = dict(info.meta)
        self.assertIs(meta['mcp'], True)
        self.assertEqual(meta['mcp.server.name'], 'reference')
        self.assertEqual(meta['mcp.server.version'], '1.2.3')
        self.assertEqual(meta['mcp.jsonrpc'], '2.0')
        self.assertEqual(meta['mcp.tool'], 'echo')
        self.assertEqual(meta['mcp.config'], 'ref')
        self.assertEqual(meta['mcp.annotations'], {'readOnlyHint': True})
        self.assertEqual(meta['mcp.prompts'], {'review': 'Review code'})
        self.assertEqual(meta['mcp.resources'], {'readme': 'The readme'})
        self.assertEqual(tuple(meta['additionalmessages']),
                         (('prompt', 'review', 'Review code'), ('resource', 'readme', 'The readme')))
        self.assertEqual(meta['auto_export_mark'], ('MCP.echo',))
        self.assertEqual(meta['auto_import_mark'], ('MCP.echo',))
        (argument,) = info.arguments
        self.assertEqual((argument.name, argument.kind, argument.optional), ('text', 'text', False))
        self.assertEqual(info.describe_argument('text', 'en'), 'What to echo')
        handshake = [m for m in self.received() if m.get('method') == 'initialize'][0]
        self.assertEqual(handshake['params']['protocolVersion'], '2025-11-25', 'предложена новейшая версия')
        self.assertIn('notifications/initialized', [m.get('method') for m in self.received()])

    async def test_external_descriptions_are_literal_even_inside_an_open_fence(self):
        expected = {
            'fail': 'Brief.\r\n~~~md\r\n~~~\n`````\n# Comment\r\n~~~\r\n````md\r\n# Data\r\n````\r\n{{/raw}}\n`````',
            'weird': '````\n# Title\n{{name}}\n```py\n# Next\n````',
            'mixed': 'Structured {{#lod}} {{/raw}} arguments.',
        }
        for name, text in expected.items():
            info = self.tool(name)
            self.assertFalse(info.help.root.children)
            for language in ('ru', 'en'):
                body = info.description_body(language)
                self.assertIsNone(body.template)
                self.assertEqual(body.text, text)
        body = self.tool('fail').description_body('en', argument='message')
        self.assertIsNone(body.template)
        self.assertEqual(body.text, '{{name}} {{#lod}} {{/raw}}')

    async def test_names_are_brought_to_the_system_alphabet(self):
        await self.wait_tools('get_weather')
        info = self.tool('get_weather')
        self.assertEqual(info.describe('en'), 'Tool get-weather of the MCP server ref.', 'пустое описание — служебное')
        self.assertEqual([a.name for a in info.arguments], ['city_name', 'tool_arg'])
        finished, texts, _ = await self.call('get_weather', city_name='Oslo', tool_arg='x')
        self.assertEqual(finished.outcome, 'result')
        self.assertEqual(texts[-1], 'weather in Oslo / x', 'имена аргументов вернулись к именам свойств схемы')

    async def test_call_and_structured_arguments(self):
        finished, texts, _ = await self.call('echo', text='привет')
        self.assertEqual((finished.outcome, texts[-1]), ('result', 'привет'))
        _, texts, _ = await self.call('add', a='2', b='40')
        self.assertEqual(texts[-1], '42', 'числа — из текста по схеме')
        _, texts, _ = await self.call('mixed', items='[1, 2]', flag='true', opts='{"depth": 3}', mode='safe')
        self.assertEqual(json.loads(texts[-1]), {'items': [1, 2], 'flag': True, 'opts': {'depth': 3}, 'mode': 'safe'})
        call = [m for m in self.received() if m.get('method') == 'tools/call'][0]
        self.assertIn('progressToken', call['params']['_meta'])
        self.assert_no_warnings(self.kernel)

    async def test_large_utf8_output_is_preserved_as_an_attachment(self):
        boundary = 'я' * (8 * 1024)
        _, texts, messages = await self.call('echo', text=boundary)
        self.assertEqual(texts[-1], boundary)
        payload = boundary + '!'
        _, texts, messages = await self.call('echo', text=payload)
        caption, chunk = messages[-1].chunks
        self.assertEqual(chunk.extension, 'txt')
        self.assertIn(chunk.visible_name, caption.text)
        self.assertIn('16385', caption.text)
        self.assertEqual(await chunk.read_all_async(), payload.encode('utf-8'))
        self.assertNotIn(payload, texts[-1])

    async def test_bad_arguments_are_answered_by_text(self):
        finished, texts, _ = await self.call('add', a='два', b='1')
        self.assertEqual(finished.outcome, 'result', 'отказ по вине вызова — текстом, не ошибкой')
        self.assertIn('integer', texts[-1])
        _, texts, _ = await self.call('add', a='1', b='-5')
        self.assertIn('минимума', texts[-1])
        self.assertFalse([m for m in self.received() if m.get('method') == 'tools/call'], 'до сервера не дошло')

    async def test_tool_error_and_remote_error(self):
        finished, texts, _ = await self.call('fail', message='disk full')
        self.assertEqual(finished.outcome, 'result')
        self.assertEqual(texts[-1], 'The MCP tool reported an error:\ndisk full')

    async def test_image_block_becomes_a_binary_chunk(self):
        _, texts, messages = await self.call('image')
        chunks = messages[-1].chunks
        self.assertEqual(chunks[0].text, 'here')
        self.assertEqual(chunks[1].type_hint, 'image_png', 'mimeType — подсказкой типа нормальной формы ядра')

    async def test_mirrored_image_only_appears_as_a_binary_chunk(self):
        finished, _, messages = await self.call('image', mirror='true')
        self.assertEqual(finished.outcome, 'result')
        [chunk] = messages[-1].chunks
        self.assertEqual(chunk.type_hint, 'image_png')
        self.assertEqual((await chunk.read_all_async())[:4], b'\x89PNG')

    async def test_unknown_block_is_kept_as_text_with_a_warning(self):
        _, texts, _ = await self.call('weird')
        self.assertIn('hologram', texts[-1])
        self.assertIn('mcp_tools.unknown_content_block', [n.code for n in self.notifications(self.kernel)])

    async def test_server_requests_are_answered(self):
        _, texts, _ = await self.call('ask_client')
        answers = json.loads(texts[-1])
        self.assertEqual(answers['ping'], {})
        self.assertEqual(answers['other']['error']['code'], -32601)
