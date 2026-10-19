# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд базовых тулов, часть «лента» (ТЗ 2.6 часть II §2.7, §2.9, §5): монтаж с защитой по ключам меты и
поколению (каждый защищённый ключ — отказ с именем, `only_if_empty`), проза правится и удаляется, горизонт комнаты;
поиск в трёх режимах, по автору, с потолком; близнецы `_interroom` локально — как пара."""
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from tests.stand.basic_tools._support import BasicToolsStandCase, as_module

PROTECTED = ('type', 'answer', 'extended_tool', 'who_can_launch_tools', 'role_filepath', 'tool_state',
             'inference.author_override')


class EditDeleteTest(BasicToolsStandCase):
    def prose(self, target, text='prose'):
        return self.add_text(target, text, author=self.root)

    async def test_prose_is_replaced_and_removed_with_the_meta_kept(self):
        target = self.agent()
        message_id = self.add_text(target, 'old', author=self.root, meta=((AREA_GLOBAL, 'source', 'test'),))
        text = await self.ok(self.root, 'edit_message', (('activity_id', target.value), ('message_id', message_id.value),
                                                         ('text', 'new')))
        self.assertIn('replaced', text)
        edited = self.message(target, message_id)
        self.assertEqual((self.text_of(edited), self.meta_of(edited)['source']), ('new', 'test'))
        text = await self.ok(self.root, 'delete_message', (('activity_id', target.value), ('message_id', message_id.value)))
        self.assertIn('removed', text)
        self.assertIsNone(self.message(target, message_id))
        again = await self.ok(self.root, 'delete_message', (('activity_id', target.value), ('message_id', message_id.value)))
        self.assertIn('no message', again)

    async def test_every_protected_key_refuses_by_name_and_the_message_stays(self):
        target = self.agent()
        for key in PROTECTED:
            with self.subTest(key):
                area = AREA_SEMILOCAL if key in ('answer', 'tool_state', 'inference.author_override') else AREA_GLOBAL
                message_id = self.add_text(target, 'guarded', author=self.root, meta=((area, key, 'x'),), module='other')
                for tool in ('edit_message', 'delete_message'):
                    extra = (('text', 'hack'),) if tool == 'edit_message' else ()
                    text = await self.ok(self.root, tool, (('activity_id', target.value), ('message_id', message_id.value))
                                         + extra)
                    self.assertIn('protected', text)
                    self.assertIn(key, text)
                self.assertEqual(self.text_of(self.message(target, message_id)), 'guarded')

    async def test_only_if_empty_protects_only_the_empty_message(self):
        from kernel.entities.message import Message
        from tests.stand.basic_tools._support import STAND_GUARD
        target = self.agent()
        with as_module('tester'):
            empty = Message((), author=self.root)
            empty.meta.set(AREA_GLOBAL, STAND_GUARD, True)
            empty_id = self.acts.kernel_add_message_atomic(target, empty)
        full_id = self.add_text(target, 'filled', author=self.root, meta=((AREA_GLOBAL, STAND_GUARD, True),))
        refused = await self.ok(self.root, 'delete_message', (('activity_id', target.value), ('message_id', empty_id.value)))
        self.assertIn('protected', refused)
        self.assertIn(STAND_GUARD, refused)
        removed = await self.ok(self.root, 'delete_message', (('activity_id', target.value), ('message_id', full_id.value)))
        self.assertIn('removed', removed)
        self.assertIsNone(self.message(target, full_id))

    async def test_outside_the_room_and_missing_are_refused(self):
        _, other_root = self.room(self.kernel)
        message_id = self.add_text(other_root, 'far', author=other_root)
        text = await self.ok(self.root, 'edit_message', (('activity_id', other_root.value), ('message_id', message_id.value),
                                                         ('text', 'x')))
        self.assertIn('outside your room', text)
        self.assertEqual(self.text_of(self.message(other_root, message_id)), 'far')
        text = await self.ok(self.root, 'edit_message_interroom', (('activity_id', other_root.value),
                                                                   ('message_id', message_id.value), ('text', 'near')))
        self.assertIn('replaced', text, 'близнец без границы комнаты в своём мире — как локальная пара')
        self.assertEqual(self.text_of(self.message(other_root, message_id)), 'near')
        nowhere = await self.ok(self.root, 'edit_message_interroom', (('activity_id', 'tool_nope'),
                                                                      ('message_id', message_id.value), ('text', 'x')))
        self.assertIn('refused', nowhere)


class SearchFeedTest(BasicToolsStandCase):
    async def test_three_modes_author_and_limit(self):
        target = self.agent()
        other = self.agent()
        a = self.add_text(target, 'Alpha beta', author=self.root)
        b = self.add_text(target, 'alpha GAMMA', author=other)
        c = self.add_text(target, 'delta', author=other)
        plain = await self.ok(self.root, 'search_feed', (('activity_id', target.value), ('query', 'alpha'), ('mode', 'plain')))
        self.assertIn(b.value, plain)
        self.assertNotIn(a.value, plain)
        nocase = await self.ok(self.root, 'search_feed', (('activity_id', target.value), ('query', 'alpha')))
        self.assertIn(a.value, nocase)
        self.assertIn(b.value, nocase)
        self.assertNotIn(c.value, nocase)
        wildcard = await self.ok(self.root, 'search_feed', (('activity_id', target.value), ('query', 'd?lt*'),
                                                             ('mode', 'wildcard')))
        self.assertIn(c.value, wildcard)
        by_author = await self.ok(self.root, 'search_feed', (('activity_id', target.value), ('query', 'alpha'),
                                                              ('author', other.value)))
        self.assertIn(b.value, by_author)
        self.assertNotIn(a.value, by_author)
        limited = await self.ok(self.root, 'search_feed', (('activity_id', target.value), ('query', 'a'),
                                                            ('max_results', '1')))
        self.assertEqual(sum(1 for line in limited.splitlines() if 'msg_' in line), 1)
        nothing = await self.ok(self.root, 'search_feed', (('activity_id', target.value), ('query', 'zzz')))
        self.assertIn('no matches', nothing)

    async def test_own_feed_by_default_and_the_room_horizon(self):
        _, other_root = self.room(self.kernel)
        self.add_text(other_root, 'secret', author=other_root)
        self.add_text(self.root, 'mine here', author=self.root)
        own = await self.ok(self.root, 'search_feed', (('query', 'mine'),))
        self.assertIn('mine here', own)
        far = await self.ok(self.root, 'search_feed', (('activity_id', other_root.value), ('query', 'secret')))
        self.assertIn('outside your room', far)
        bad_mode = await self.ok(self.root, 'search_feed', (('query', 'x'), ('mode', 'regex')))
        self.assertIn('mode', bad_mode)
