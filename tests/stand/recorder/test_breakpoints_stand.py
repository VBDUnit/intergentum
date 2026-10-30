# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля записи: точки останова (ТЗ `TZ_module_recorder` §13, п. 9). Синхронные поводы ставят паузу в той же
операции: сразу после вызова двери ядра мир уже на паузе."""
import os

from kernel.entities.chunks import TextChunk
from tests.stand.recorder._support import RecorderStandCase, as_module

TREE = '''
assert = "str.contains"
fragment = "секрет"
'''


class BreakpointsTest(RecorderStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.agent_id = self.agent(self.kernel, self.room_id)

    async def put(self, params):
        return (await self.tab('breakpoint_add', params))['id']

    def item(self, identifier):
        return next(item for item in self.module('model').get('breakpoints') if item['id'] == identifier)

    def tool_activity(self, name='probe_tool'):
        return self.tool(self.kernel, self.agent_id, name)

    async def test_agent_wrote_anything_pauses_at_once(self):
        bp = await self.put({'kind': 'wrote', 'who': 'agent'})
        self.say('от человека')
        self.assertFalse(self.paused(), 'автор не агент — мимо')
        self.say('ответ агента', self.agent_id, author=self.agent_id)
        self.assertTrue(self.paused(), 'пауза в той же операции, что добавила сообщение')
        self.assertTrue(self.item(bp)['hit'])
        self.assertTrue(self.notifications(self.kernel, code='recorder.breakpoint_hit'))
        self.resume()
        self.assertFalse(self.item(bp)['hit'], 'снятие паузы гасит подсветку')

    async def test_text_case_insensitive_across_streamed_pieces(self):
        await self.put({'kind': 'wrote', 'who': 'agent', 'list': [self.agent_id.value], 'what': 'text',
                        'text': 'Привет МИР'})
        message_id = self.say('сначала привет ', self.agent_id, author=self.agent_id)
        self.assertFalse(self.paused())
        with as_module('tester'):
            self.acts.kernel_append_chunk_atomic(self.agent_id, message_id, TextChunk('мир, как дела'))
        self.assertTrue(self.paused(), 'текст на стыке порций пойман')
        self.resume()

    async def test_text_case_sensitive_and_other_agent(self):
        other = self.agent(self.kernel, self.room_id)
        await self.put({'kind': 'wrote', 'who': 'agent', 'list': [self.agent_id.value], 'what': 'text',
                        'text': 'Стоп', 'case': True})
        self.say('Стоп', other, author=other)
        self.assertFalse(self.paused(), 'агент не из списка')
        self.say('стоп', self.agent_id, author=self.agent_id)
        self.assertFalse(self.paused(), 'регистр учитывается')
        self.say('Стоп', self.agent_id, author=self.agent_id)
        self.assertTrue(self.paused())
        self.resume()

    async def test_tree_is_checked_async(self):
        await self.put({'kind': 'wrote', 'who': 'agent', 'what': 'tree', 'tree': TREE})
        self.say('обычное', self.agent_id, author=self.agent_id)
        self.say('тут секрет', self.agent_id, author=self.agent_id)
        self.assertTrue(await self.wait_for(self.paused, 5), 'дерево — асинхронно, с опозданием')
        self.resume()
        with self.assertRaises(ValueError):
            await self.put({'kind': 'wrote', 'what': 'tree', 'tree': 'assert = "no.such"'})

    async def test_tool_wrote_by_name(self):
        await self.put({'kind': 'wrote', 'who': 'tool', 'list': ['probe_tool']})
        tool_id = self.tool_activity()
        self.say('результат тула', self.agent_id, author=tool_id)
        self.assertTrue(self.paused())
        self.resume()

    async def test_agent_and_tool_appear_and_go(self):
        appeared = await self.put({'kind': 'agent_appeared'})
        agent = self.agent(self.kernel, self.room_id)
        self.assertTrue(self.paused())
        self.resume()
        await self.tab('breakpoint_remove', {'id': appeared})
        await self.put({'kind': 'tool_appeared', 'list': ['probe_tool']})
        self.tool_activity('other_tool')
        self.assertFalse(self.paused(), 'тул не из списка')
        tool_id = self.tool_activity()
        self.assertTrue(self.paused())
        self.resume()
        await self.put({'kind': 'tool_gone', 'list': ['probe_tool']})
        with as_module('tester'):
            self.acts.kernel_delete_activity_atomic(tool_id)
        self.assertTrue(self.paused())
        self.resume()
        await self.put({'kind': 'agent_gone', 'list': [agent.value]})
        with as_module('tester'):
            self.acts.kernel_delete_activity_atomic(agent)
        self.assertTrue(self.paused())
        self.resume()

    async def test_act_called_but_not_by_the_recorder_itself(self):
        await self.put({'kind': 'act_called', 'list': ['fs.binary.write_async', 'fs.file.rename_async',
                                                       'fs.dir.list_async']})
        recording = await self.record_some(('a',))
        self.assertFalse(self.paused(), 'записи рекордера точку не будят')
        self.assertTrue(self.files(recording))
        await self.put({'kind': 'act_called'})
        path = os.path.join(self.work, 'probe.txt')
        with as_module('tester'):
            self.kernel.acts.kernel_get_act_atomic('fs.file.write').run(path, b'x')
        self.assertTrue(self.paused(), 'акт записи файла по умолчанию — ловится')
        self.resume()

    async def test_time_reached_is_one_shot(self):
        bp = await self.put({'kind': 'time_reached', 'date': '2000-01-01', 'time': '00:00'})
        self.assertTrue(await self.wait_for(self.paused, 5))
        self.assertFalse(self.item(bp)['enabled'], 'одноразовая')
        self.resume()
        with self.assertRaises(ValueError):
            await self.put({'kind': 'time_reached'})
        with self.assertRaises(ValueError):
            await self.put({'kind': 'time_reached', 'time': '25:99'})

    async def test_disabled_and_removed_do_not_fire_and_subscriptions_go(self):
        bp = await self.put({'kind': 'agent_appeared'})
        await self.tab('breakpoint_toggle', {'id': bp, 'enabled': False})
        self.agent(self.kernel, self.room_id)
        self.assertFalse(self.paused())
        created = 'after_kernel_create_agent_activity_atomic'
        before = len(self.kernel.events.kernel_get_subscriptions_atomic(created))
        await self.tab('breakpoint_toggle', {'id': bp, 'enabled': True})
        await self.tab('breakpoint_remove', {'id': bp})
        self.agent(self.kernel, self.room_id)
        self.assertFalse(self.paused())
        self.assertEqual(self.module('model').get('breakpoints'), [])
        self.assertEqual(len(self.kernel.events.kernel_get_subscriptions_atomic(created)), before,
                         'снятая точка — без подписок')

    async def test_paused_world_is_not_checked(self):
        bp = await self.put({'kind': 'agent_appeared'})
        await self.tab('pause')
        self.agent(self.kernel, self.room_id)
        self.assertEqual(self.item(bp)['hits'], 0)
        self.resume()

    async def test_kinds_and_bad_params(self):
        kinds = await self.tab('breakpoint_kinds')
        self.assertEqual({item['kind'] for item in kinds}, {'wrote', 'agent_appeared', 'tool_appeared', 'agent_gone',
                                                           'tool_gone', 'act_called', 'time_reached'})
        for bad in ({'kind': 'nope'}, {'kind': 'wrote', 'who': 'cat'}, {'kind': 'wrote', 'what': 'text'},
                    {'kind': 'agent_gone', 'list': 'x'}, {'kind': 'agent_appeared', 'extra': 1}, 'x'):
            with self.assertRaises(ValueError, msg=repr(bad)):
                await self.put(bad)
