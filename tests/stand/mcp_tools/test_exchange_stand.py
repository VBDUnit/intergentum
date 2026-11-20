# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обмен с сервером сверх простого вызова (ТЗ модуля М4; арх §6, §7, Р7, Р8): вложения в аргументы (base64, один и
набор, потолок, медиатип), структурный ответ по `outputSchema`, корневые папки (`roots/list` из настроек и рабочей
папки, `list_changed` при правке настроек), «список тулов изменился» — новый аватар появляется, пропавший уходит,
сироты запросов к модели после снимка сносятся."""
import importlib
import json
import os

from tests.stand.mcp_tools._support import MODULE, McpStandCase, as_module, module_dir, server_entry

PNG = b'\x89PNG\r\n\x1a\n' + b'\x00' * 40


class BinaryArgumentsTest(McpStandCase):
    OVERRIDES = {('limits', 'max_binary_out_bytes'): 100}

    def chunk(self, data, hint='image_png'):
        return self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint=hint)

    async def test_chunks_become_base64_by_the_schema(self):
        info = self.tool('store')
        self.assertEqual({a.name: a.kind for a in info.arguments}, {'data': 'chunks', 'files': 'chunks'})
        _, texts, _ = await self.call('store', data=(self.chunk(PNG),), files=(self.chunk(b'ab'), self.chunk(b'xyz')))
        self.assertEqual(json.loads(texts[-1]), {'data': len(PNG), 'files': [2, 3]})
        self.assert_no_warnings(self.kernel)

    async def test_refusals_and_media_type_warning(self):
        _, texts, _ = await self.call('store', data=(self.chunk(b'a'), self.chunk(b'b')))
        self.assertIn('exactly one attachment', texts[-1])
        _, texts, _ = await self.call('store', data=(self.chunk(b'x' * 101),))
        self.assertIn('exceeds the MCP transport limit', texts[-1])
        _, texts, _ = await self.call('store', data=(self.chunk(b'abc', hint='text_plain'),))
        self.assertEqual(json.loads(texts[-1]), {'data': 3}, 'не тот тип — отправлено')
        self.assertIn('mcp_tools.binary_dropped', [n.code for n in self.notifications(self.kernel)])


class StructuredTest(McpStandCase):
    async def test_structured_answers(self):
        self.assertEqual(dict(self.tool('stats').meta)['mcp.output_schema']['required'], ['count'])
        _, texts, _ = await self.call('stats')
        self.assertEqual(texts[-1], 'three', 'есть текст — он и ответ')
        _, texts, _ = await self.call('stats', bare='true')
        self.assertEqual(json.loads(texts[-1]), {'count': 3}, 'текста нет — структура текстом')
        self.assert_no_warnings(self.kernel)
        _, texts, _ = await self.call('stats', broken='true')
        self.assertIn('does not match the server schema', texts[-1])
        self.assertIn('mcp_tools.structured_invalid', [n.code for n in self.notifications(self.kernel)])


class RootsTest(McpStandCase):
    OVERRIDES = {('roots', 'paths'): ['/srv/data dir', '/home/x']}

    def servers(self):
        return {'ref': server_entry('--log', self.log_path())}

    async def test_roots_from_settings_and_changes(self):
        handshake = [m for m in self.received() if m.get('method') == 'initialize'][0]
        self.assertEqual(handshake['params']['capabilities']['roots'], {'listChanged': True})
        _, texts, _ = await self.call('roots')
        self.assertEqual(json.loads(texts[-1]), {'roots': [{'name': 'data dir', 'uri': 'file:///srv/data%20dir'},
                                                           {'name': 'x', 'uri': 'file:///home/x'}]})
        path = os.path.join(module_dir(), 'settings.toml')
        with open(path, encoding='utf-8') as stream:
            text = stream.read()
        with open(path, 'w', encoding='utf-8') as stream:
            stream.write(text.replace('"/home/x"', '"/home/y"'))
        changed = await self.wait_for(lambda: any(m.get('method') == 'notifications/roots/list_changed'
                                                  for m in self.received()))
        self.assertTrue(changed, 'правка настроек на ходу — серверу list_changed')
        _, texts, _ = await self.call('roots')
        self.assertIn('file:///home/y', texts[-1])


class ResourceLinksTest(McpStandCase):
    """Ссылки на ресурсы (вопрос В5): текст и картинка вытянуты `resources/read` в чанки; ресурс, которого нет, —
    ссылка с метой `mcp.resource_uri`."""

    def servers(self):
        return {'ref': server_entry('--log', self.log_path())}

    async def test_links_are_read_or_kept(self):
        finished, _, messages = await self.call('links')
        self.assertEqual(finished.outcome, 'result', finished.error_text)
        chunks = messages[-1].chunks
        self.assertEqual([getattr(chunk, 'text', None) for chunk in chunks][0], 'read me')
        self.assertFalse(hasattr(chunks[1], 'text'), 'картинка — бинарным чанком')
        self.assertIn('file:///missing', chunks[2].text)
        meta = {key.name: value for key, value in chunks[2].meta.all_pairs_raw()}
        self.assertEqual(meta.get('mcp.resource_uri'), 'file:///missing', meta)
        reads = [m for m in self.received() if m.get('method') == 'resources/read']
        self.assertEqual(len(reads), 3)
        self.assert_no_warnings(self.kernel)


class ResourceLinksOffTest(McpStandCase):
    OVERRIDES = {('tools', 'resolve_resource_links'): False}

    def servers(self):
        return {'ref': server_entry('--log', self.log_path())}

    async def test_links_stay_links(self):
        _, _, messages = await self.call('links')
        self.assertTrue(all('resource' in chunk.text for chunk in messages[-1].chunks))
        self.assertFalse([m for m in self.received() if m.get('method') == 'resources/read'])


class ListChangedTest(McpStandCase):
    async def catalog_names(self):
        with as_module('tester'):
            view = await self.kernel.modules.kernel_call_module_function_async(
                MODULE, 'get_settings_catalog', 'mcp_servers')
        return {row['title'] for row in view['ref']['children']['skill_tools']['rows']}

    async def test_tools_list_changed_resyncs_avatars(self):
        self.assertNotIn('grown', await self.catalog_names())
        await self.call('grow')
        await self.wait_tools('grown')
        self.assertIn('grown', await self.catalog_names())
        _, texts, _ = await self.call('grown')
        self.assertEqual(texts[-1], 'grown works')
        await self.call('shrink')
        self.assertTrue(await self.wait_for(lambda: not self.kernel.tools.kernel_tool_exists_atomic('grown')),
                        'пропавший тул — аватар снят')
        self.assertNotIn('grown', await self.catalog_names())
        self.assert_no_warnings(self.kernel)


class OrphansTest(McpStandCase):
    async def test_sampling_orphans_after_a_snapshot_are_dropped(self):
        from kernel.entities.activity import AgentActivityParams
        from kernel.entities.meta import AREA_SEMILOCAL
        state = importlib.import_module('modules.mcp_tools.state')
        snapshots = importlib.import_module('modules.mcp_tools.handlers.snapshots')
        ctx = state.CTX
        orphan = ctx.kernel_create_agent_room_atomic(None, AgentActivityParams(), 'local',
                                                     ((AREA_SEMILOCAL, 'mcp_sampling', True),))
        other = ctx.kernel_create_agent_room_atomic(None, AgentActivityParams(), 'local')
        for room in (orphan, other):
            state.RESTORED_ROOMS.set(room.value, room)
        await snapshots.drop_orphans()
        exists = self.kernel.activities.kernel_activity_exists_atomic
        self.assertFalse(exists(orphan), 'сирота снесена')
        self.assertTrue(exists(other), 'чужая комната цела')
        self.assertIn('mcp_tools.sampling_orphan_dropped', [n.code for n in self.notifications(self.kernel)])
