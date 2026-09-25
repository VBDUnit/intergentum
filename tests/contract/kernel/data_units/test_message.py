# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.7 §3.4: сообщение изменяется только операциями ядра; мутация → поколение +1 и пара событий; замена
содержимого требует `meta_mode`; чужие области не тронуты ни в одном режиме; мета — по id под замком."""
from kernel.activities import (KEEP_META, MERGE_KEEP, MERGE_OVERWRITE, MERGE_SILENT, MERGE_STRICT,
                               PUBLIC_REPLACE_REST_MERGE, REPLACE_ALL, MetaModeError)
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message, MessageNotInFeedError, ServiceAuthor
from kernel.entities.meta import AREA_GLOBAL, AREA_LOCAL, AREA_SEMILOCAL
from kernel.events import EventVetoedError, HandlerResult
from tests.contract.kernel.data_units._support import UnitsContractCase, as_activity, as_module, text_message


class MessageMutationTest(UnitsContractCase):
    def test_fields_are_closed_and_mutations_go_through_kernel_operations(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        _, root = self.room(kernel)
        message = text_message('a')
        with self.assertRaises(AttributeError):
            message.author = ServiceAuthor.STDIN
        with self.assertRaises(MessageNotInFeedError):
            message.append_chunk_atomic(TextChunk('b'))       # вне ленты мутировать нельзя: операции — над лентой
        with as_module('a'):
            mid = acts.kernel_add_message_atomic(root, message)
            live = acts.kernel_get_message_atomic(root, mid)
            self.assertIs(live, message, 'живой объект, не копия')
            self.assertIsNotNone(live.time, 'метку времени ставит ядро при укладке')
            before = live.change_counter
            acts.kernel_append_chunk_atomic(root, mid, TextChunk('b'))
            self.assertEqual([c.text for c in live.chunks_non_atomic()], ['a', 'b'])
            acts.kernel_insert_chunk_at_atomic(root, mid, 0, TextChunk('z'))
            acts.kernel_remove_chunk_atomic(root, mid, 1)
            self.assertEqual([c.text for c in live.chunks_non_atomic()], ['z', 'b'])
            self.assertEqual(live.change_counter, before + 3)
        snapshot = live.chunks_non_atomic()
        with self.assertRaises((AttributeError, TypeError)):
            snapshot.append(TextChunk('x'))

    def test_meta_operation_emits_change_event_with_meta_changed_and_moves_generation(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        _, root = self.room(kernel)
        seen = []
        self.subscribe(kernel, 'after_kernel_change_message_meta_atomic', lambda p: seen.append(p))
        with as_module('a'):
            mid = acts.kernel_add_message_atomic(root, text_message('a'))
            live = acts.kernel_get_message_atomic(root, mid)
            before = live.change_counter
            live.meta.set(AREA_GLOBAL, 'answer', True)
            self.assertEqual(live.change_counter, before + 1)
            with live.meta.scope(AREA_GLOBAL, 'compress.disable'):
                pass
        self.assertGreaterEqual(len(seen), 3)
        self.assertEqual((seen[0].activity_id, seen[0].message_id), (root, mid))
        self.assertTrue(seen[0].meta_changed)
        self.assertFalse(seen[0].data_changed)
        self.assertIs(seen[0].message, live)

    def test_veto_before_meta_change_leaves_meta_untouched(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        _, root = self.room(kernel)
        self.subscribe(kernel, 'before_kernel_change_message_meta_atomic', lambda p: HandlerResult.veto('нельзя'))
        with as_module('a'):
            mid = acts.kernel_add_message_atomic(root, text_message('a'))
            live = acts.kernel_get_message_atomic(root, mid)
            with self.assertRaises(EventVetoedError):
                live.meta.set(AREA_GLOBAL, 'answer', True)
            self.assertFalse(live.meta.has(AREA_GLOBAL, 'answer'))

    def test_meta_of_a_message_outside_a_feed_mutates_without_kernel_events(self):
        kernel = self.make_units_kernel()
        seen = []
        self.subscribe(kernel, 'after_kernel_change_message_meta_atomic', lambda p: seen.append(p))
        message = text_message('free')
        with as_module('a'):
            message.meta.set(AREA_GLOBAL, 'k', 1)
        self.assertEqual(seen, [])
        self.assertEqual(message.meta.get(AREA_GLOBAL, 'k'), 1)

    def test_default_author_comes_from_the_action_context(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        with as_activity('tester', root, room_id):
            mid = acts.kernel_add_message_atomic(root, Message((TextChunk('x'),)))
        self.assertEqual(acts.kernel_get_message_atomic(root, mid).author, root)
        with as_module('tester'):
            mid2 = acts.kernel_add_message_atomic(root, Message((), author=ServiceAuthor.STDIN))
            mid3 = acts.kernel_add_message_atomic(root, Message(()))
        self.assertEqual(acts.kernel_get_message_atomic(root, mid2).author, ServiceAuthor.STDIN)
        self.assertIsNone(acts.kernel_get_message_atomic(root, mid3).author, 'пустое сообщение без автора штатно')


class ReplaceContentTest(UnitsContractCase):
    def _prepare(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        _, root = self.room(kernel)
        with as_module('a'):
            mid = acts.kernel_add_message_atomic(root, text_message('old'))
            live = acts.kernel_get_message_atomic(root, mid)
            live.meta.set(AREA_GLOBAL, 'shared', 'old')
            live.meta.set(AREA_GLOBAL, 'only_old', 1)
            live.meta.set(AREA_LOCAL, 'a.local', 'mine')
        with as_module('b'):
            live.meta.set(AREA_SEMILOCAL, 'b.state', 'theirs')
            live.meta.set(AREA_LOCAL, 'b.secret', 'hidden')
        source = text_message('new')
        with as_module('a'):
            source.meta.set(AREA_GLOBAL, 'shared', 'new')
            source.meta.set(AREA_GLOBAL, 'only_new', 2)
            source.meta.set(AREA_LOCAL, 'a.local', 'updated')
        return kernel, acts, root, mid, live, source

    def _foreign_untouched(self, live):
        with as_module('b'):
            self.assertEqual(live.meta.get(AREA_SEMILOCAL, 'b.state'), 'theirs')
            self.assertEqual(live.meta.get(AREA_LOCAL, 'b.secret'), 'hidden')

    def test_meta_mode_is_mandatory_and_must_be_a_known_mode(self):
        kernel, acts, root, mid, live, source = self._prepare()
        with as_module('a'):
            with self.assertRaises(TypeError):
                acts.kernel_replace_message_content_atomic(root, mid, source)
            with self.assertRaises(MetaModeError):
                acts.kernel_replace_message_content_atomic(root, mid, source, 'whatever')
            with self.assertRaises(MetaModeError):
                acts.kernel_replace_message_content_atomic(root, mid, source, lambda a, b: a)
        self.assertEqual(live.chunks_non_atomic()[0].text, 'old')

    def test_replace_all_replaces_own_keys_and_keeps_foreign(self):
        kernel, acts, root, mid, live, source = self._prepare()
        author, ident = live.author, live.id
        with as_module('a'):
            report = acts.kernel_replace_message_content_atomic(root, mid, source, REPLACE_ALL)
            self.assertEqual(live.chunks_non_atomic()[0].text, 'new')
            self.assertIs(live.id, ident)
            self.assertEqual(live.author, author)
            self.assertEqual(live.meta.get(AREA_GLOBAL, 'shared'), 'new')
            self.assertEqual(live.meta.get(AREA_GLOBAL, 'only_new'), 2)
            self.assertFalse(live.meta.has(AREA_GLOBAL, 'only_old'), 'свои старые удалены')
            self.assertEqual(live.meta.get(AREA_LOCAL, 'a.local'), 'updated')
        self._foreign_untouched(live)
        self.assertIn('shared', report.replaced)

    def test_merge_modes_report_collisions(self):
        kernel, acts, root, mid, live, source = self._prepare()
        with as_module('a'):
            report = acts.kernel_replace_message_content_atomic(root, mid, source, MERGE_KEEP)
            self.assertEqual(live.meta.get(AREA_GLOBAL, 'shared'), 'old')
            self.assertEqual(live.meta.get(AREA_GLOBAL, 'only_new'), 2)
            self.assertTrue(live.meta.has(AREA_GLOBAL, 'only_old'))
            self.assertIn('shared', report.kept)
            self.assertTrue(self.notifications(kernel, 'activities.meta_merge_collision', 'WARNING'))
            report = acts.kernel_replace_message_content_atomic(root, mid, source, MERGE_OVERWRITE)
            self.assertEqual(live.meta.get(AREA_GLOBAL, 'shared'), 'new')
            self.assertIn('shared', report.replaced)
            source.meta.set(AREA_GLOBAL, 'shared', 'newer')
            with self.assertRaises(MetaModeError):
                acts.kernel_replace_message_content_atomic(root, mid, source, MERGE_STRICT)
            self.assertEqual(live.meta.get(AREA_GLOBAL, 'shared'), 'new', 'строгий режим ничего не меняет')
            count = len(self.notifications(kernel, 'activities.meta_merge_collision'))
            acts.kernel_replace_message_content_atomic(root, mid, source, MERGE_SILENT)
            self.assertEqual(live.meta.get(AREA_GLOBAL, 'shared'), 'newer')
            self.assertEqual(len(self.notifications(kernel, 'activities.meta_merge_collision')), count, 'молча')
            acts.kernel_replace_message_content_atomic(root, mid, text_message('z'), KEEP_META)
            self.assertEqual(live.meta.get(AREA_GLOBAL, 'shared'), 'newer')
            self.assertEqual(live.chunks_non_atomic()[0].text, 'z')
            acts.kernel_replace_message_content_atomic(root, mid, source, PUBLIC_REPLACE_REST_MERGE)
            self.assertFalse(live.meta.has(AREA_GLOBAL, 'only_old'), 'публичные заменены')
            self.assertEqual(live.meta.get(AREA_LOCAL, 'a.local'), 'updated')
        self._foreign_untouched(live)

    def test_truth_is_the_live_meta_by_id_not_the_callers_copy(self):
        kernel, acts, root, mid, live, source = self._prepare()
        with as_module('b'):
            # У «посредника» в руках чужие ключи в исходнике: он не может ни заменить их, ни удалить.
            source.meta.set(AREA_SEMILOCAL, 'b.state', 'forged')
        with as_module('a'):
            report = acts.kernel_replace_message_content_atomic(root, mid, source, REPLACE_ALL)
        self._foreign_untouched(live)
        self.assertGreaterEqual(report.invisible, 1, 'чужие ключи исходника — «не видны и не тронуты»')
