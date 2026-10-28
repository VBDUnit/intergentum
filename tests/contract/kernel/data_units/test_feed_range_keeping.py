# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Я1 ТЗ `module_compress` (решение архитектора 27.10): замена куска ленты с сохранёнными. Элемент раскладки — новое
сообщение или id сообщения куска, которое остаётся тем же живым объектом на своём месте; убираются только прочие.
Сценарий-источник: сжатие вливает результат, а пустой слот вызова тула, заполненный пересылкой за время сжатия,
должен остаться заполненным."""
from kernel.activities import FeedRangeError
from kernel.entities.cas import CasOutcome
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from tests.contract.kernel.data_units._support import UnitsContractCase, as_module, text_message


def _texts(acts, root):
    return [''.join(chunk.text for chunk in message.chunks_non_atomic())
            for message in acts.kernel_get_feed_messages_non_atomic(root)]


class FeedRangeKeepingTest(UnitsContractCase):
    def _feed(self, kernel, texts):
        _, root = self.room(kernel)
        with as_module('a'):
            ids = [kernel.activities.kernel_add_message_atomic(root, text_message(text)) for text in texts]
        return root, ids

    def test_kept_slot_filled_after_freeze_stays_filled_and_is_the_same_object(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        _, root = self.room(kernel)
        with as_module('a'):
            a = acts.kernel_add_message_atomic(root, text_message('a'))
            slot = Message(())
            slot.meta.set(AREA_GLOBAL, 'answer', True)
            slot_id = acts.kernel_add_message_atomic(root, slot)
            c = acts.kernel_add_message_atomic(root, text_message('c'))
            frozen = acts.kernel_get_feed_snapshot_non_atomic(root)       # заморозка сжатия: слот ещё пуст
            self.assertEqual(len(frozen.messages[1].chunks), 0)
            acts.kernel_replace_or_add_message_atomic(root, slot_id, text_message('ответ тула'))  # пересылка
            live = acts.kernel_get_message_atomic(root, slot_id)
            tail = acts.kernel_add_message_atomic(root, text_message('после'))
            new_ids = acts.kernel_replace_feed_range_atomic(root, a, c, (text_message('выжимка'), slot_id,
                                                                         text_message('выжимка 2')))
        self.assertEqual(_texts(acts, root), ['выжимка', 'ответ тула', 'выжимка 2', 'после'])
        self.assertIs(acts.kernel_get_message_atomic(root, slot_id), live, 'тот же живой объект')
        self.assertFalse(live.is_deleted)
        self.assertEqual(len(new_ids), 2, 'вернуть — id новых, сохранённые не в счёт')
        self.assertEqual(acts.kernel_get_feed_messages_non_atomic(root)[-1].id, tail)

    def test_removed_and_new_go_between_kept_in_layout_order(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        root, ids = self._feed(kernel, 'abcdef')
        with as_module('a'):
            acts.kernel_replace_feed_range_atomic(root, ids[0], ids[4],
                                                  (ids[1], text_message('X'), text_message('Y'), ids[3]))
        self.assertEqual(_texts(acts, root), ['b', 'X', 'Y', 'd', 'f'])

    def test_kept_gone_from_the_span_is_skipped(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        root, ids = self._feed(kernel, 'abcde')
        with as_module('a'):
            acts.kernel_remove_message_atomic(root, ids[2])                   # законно удалён за время сжатия
            acts.kernel_replace_feed_range_atomic(root, ids[0], ids[3],
                                                  (text_message('X'), ids[2], text_message('Y'), ids[4]))
        self.assertEqual(_texts(acts, root), ['X', 'Y', 'e'], 'удалённый пропущен; вне куска — не тронут и не двинут')

    def test_kept_out_of_order_or_twice_is_refused_and_feed_untouched(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        root, ids = self._feed(kernel, 'abcd')
        with as_module('a'):
            with self.assertRaises(FeedRangeError):
                acts.kernel_replace_feed_range_atomic(root, ids[0], ids[3], (ids[2], text_message('X'), ids[1]))
            with self.assertRaises(FeedRangeError):
                acts.kernel_replace_feed_range_atomic(root, ids[0], ids[3], (ids[1], ids[1]))
        self.assertEqual(_texts(acts, root), ['a', 'b', 'c', 'd'])

    def test_one_event_pair_removed_only_the_others(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        root, ids = self._feed(kernel, 'abcd')
        before, after = [], []

        def on_before(payload):
            # метки убираемых читаются в «перед», пока они в ленте (так делают роли)
            before.append([acts.kernel_get_message_atomic(root, mid).id for mid in payload.message_ids])

        self.subscribe(kernel, 'before_kernel_replace_feed_range_atomic', on_before)
        self.subscribe(kernel, 'after_kernel_replace_feed_range_atomic', lambda p: after.append(p))
        x = text_message('X')
        with as_module('a'):
            acts.kernel_replace_feed_range_atomic(root, ids[0], ids[3], (ids[0], x, ids[2]))
        self.assertEqual(before, [[ids[1], ids[3]]])
        self.assertEqual(len(after), 1)
        self.assertEqual(after[0].removed_ids, (ids[1], ids[3]))
        self.assertEqual([message.id for _activity, message in after[0].items], [x.id])
        self.assertEqual(after[0].item_anchor_ids, (ids[0],))

    def test_cas_twin_takes_the_same_layout(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        root, ids = self._feed(kernel, 'abc')
        with as_module('a'):
            generation = acts.kernel_get_feed_generation_atomic(root)
            stale = acts.kernel_cas_replace_feed_range_atomic(generation - 1, root, ids[0], ids[2],
                                                              (text_message('X'), ids[1]))
            self.assertIsInstance(stale, CasOutcome)
            self.assertFalse(stale)
            self.assertEqual(_texts(acts, root), ['a', 'b', 'c'])
            done = acts.kernel_cas_replace_feed_range_atomic(generation, root, ids[0], ids[2],
                                                             (text_message('X'), ids[1]))
        self.assertTrue(done)
        self.assertEqual(_texts(acts, root), ['X', 'b'])

    def test_live_feed_view_method_takes_the_same_layout(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        root, ids = self._feed(kernel, 'abc')
        with as_module('a'):
            feed = acts.kernel_get_activity_atomic(root).feed
            feed.replace_range_atomic(ids[0], ids[2], (ids[1], text_message('Z')))
        self.assertEqual(_texts(acts, root), ['b', 'Z'])


class FeedRangeKeepingWithNewChunksTest(UnitsContractCase):
    """Я1-бис: элемент `(id, чанки)` — сохраняемое с новыми чанками; автор, id и мета прежние."""

    def test_kept_message_gets_new_chunks_and_keeps_everything_else(self):
        from kernel.entities.chunks import TextChunk
        kernel = self.make_units_kernel()
        acts = kernel.activities
        _, root = self.room(kernel)
        with as_module('recognizer'):
            answer = text_message('очень длинный ответ тула')
            answer.meta.set(AREA_GLOBAL, 'answer', True)
        with as_module('a'):
            first = acts.kernel_add_message_atomic(root, text_message('a'))
            answer_id = acts.kernel_add_message_atomic(root, answer)
            last = acts.kernel_add_message_atomic(root, text_message('c'))
            live = acts.kernel_get_message_atomic(root, answer_id)
            author = live.author
            acts.kernel_replace_feed_range_atomic(root, first, last, (text_message('X'),
                                                                      (answer_id, (TextChunk('выжимка'),))))
        self.assertEqual(_texts(acts, root), ['X', 'выжимка'])
        self.assertIs(acts.kernel_get_message_atomic(root, answer_id), live)
        self.assertEqual(live.author, author)
        self.assertEqual(live.meta.get(AREA_GLOBAL, 'answer'), True, 'мета не тронута')

    def test_payload_carries_edits_and_gone_message_is_skipped_with_its_chunks(self):
        from kernel.entities.chunks import TextChunk
        kernel = self.make_units_kernel()
        acts = kernel.activities
        root, ids = FeedRangeKeepingTest._feed(self, kernel, 'abcd')
        after = []
        self.subscribe(kernel, 'after_kernel_replace_feed_range_atomic', lambda p: after.append(p))
        with as_module('a'):
            acts.kernel_remove_message_atomic(root, ids[2])
            acts.kernel_replace_feed_range_atomic(root, ids[0], ids[3], ((ids[1], (TextChunk('B'),)),
                                                                         (ids[2], (TextChunk('C'),))))
        self.assertEqual(_texts(acts, root), ['B'])
        self.assertEqual([message.id for _activity, message in after[0].edited_items], [ids[1]])
        self.assertEqual(after[0].removed_ids, (ids[0], ids[3]))

    def test_new_chunks_must_be_chunks(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        root, ids = FeedRangeKeepingTest._feed(self, kernel, 'ab')
        with as_module('a'):
            with self.assertRaises(TypeError):
                acts.kernel_replace_feed_range_atomic(root, ids[0], ids[1], ((ids[0], ('не чанк',)),))
        self.assertEqual(_texts(acts, root), ['a', 'b'])
