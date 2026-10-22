# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Замена сообщений по мете (арх 040 §3.1; ТЗ 2.5 §6 К-1): совпадение по паре «ключ + значение», «не нашлось —
положить пачку по индексу», возврат вынутых сообщений; без новых параметров — прежнее поведение; одна операция —
параллельные замены не дают двух пачек."""
import threading

from kernel.activities import FeedRangeError
from kernel.entities.meta import AREA_GLOBAL
from tests.contract.kernel.data_units._support import UnitsContractCase, as_module, text_message

KEY = 'pack'


def tagged(text, value):
    message = text_message(text)
    message.meta.set(AREA_GLOBAL, KEY, value)
    return message


class ReplaceByMetaTest(UnitsContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_units_kernel()
        self.acts = self.kernel.activities
        _, self.root = self.room(self.kernel)

    def texts(self):
        return [m.chunks_non_atomic()[0].text for m in self.acts.kernel_get_feed_messages_non_atomic(self.root)]

    def add(self, message):
        with as_module('owner'):
            return self.acts.kernel_add_message_atomic(self.root, message)

    def replace(self, pack, **options):
        with as_module('owner'):
            return self.acts.kernel_replace_messages_by_meta_atomic(self.root, KEY, pack, **options)

    def test_value_selects_only_its_own_pack(self):
        for message in (tagged('a1', 'a'), text_message('x'), tagged('b1', 'b'), tagged('a2', 'a')):
            self.add(message)
        removed = self.replace((tagged('A', 'a'),), stop_when_key_not_found=False, meta_value='a')
        self.assertEqual(self.texts(), ['A', 'x', 'b1'])
        self.assertEqual([m.chunks_non_atomic()[0].text for m in removed], ['a1', 'a2'])

    def test_nothing_found_with_insert_at_places_the_pack(self):
        self.add(text_message('x'))
        self.add(text_message('y'))
        removed = self.replace((tagged('P1', 'p'), tagged('P2', 'p')), stop_when_key_not_found=False, insert_at=0)
        self.assertEqual(removed, ())
        self.assertEqual(self.texts(), ['P1', 'P2', 'x', 'y'])

    def test_insert_at_into_an_empty_feed_and_at_the_end(self):
        self.replace((tagged('P', 'p'),), stop_when_key_not_found=False, insert_at=0)
        self.assertEqual(self.texts(), ['P'])
        self.replace((tagged('Q', 'q'),), stop_when_key_not_found=False, meta_value='q', insert_at=1)
        self.assertEqual(self.texts(), ['P', 'Q'])

    def test_insert_at_out_of_the_feed_is_refused_and_changes_nothing(self):
        self.add(text_message('x'))
        with self.assertRaises(FeedRangeError):
            self.replace((tagged('P', 'p'),), stop_when_key_not_found=False, insert_at=2)
        self.assertEqual(self.texts(), ['x'])

    def test_found_ignores_insert_at(self):
        self.add(text_message('x'))
        self.add(tagged('old', 'p'))
        removed = self.replace((tagged('new', 'p'),), stop_when_key_not_found=False, insert_at=0)
        self.assertEqual(self.texts(), ['x', 'new'], 'место — первого вынутого, не индекс вставки')
        self.assertEqual(len(removed), 1)

    def test_without_new_options_old_behaviour_stays(self):
        self.add(text_message('x'))
        self.assertEqual(self.replace((tagged('P', 'p'),)), ())
        self.assertEqual(self.texts(), ['x'], 'не нашлось и индекса нет — лента не меняется')

    def test_returns_removed_messages_not_ids(self):
        self.add(tagged('old', 'p'))
        removed = self.replace((), stop_when_key_not_found=False)
        self.assertEqual(len(removed), 1)
        self.assertEqual(removed[0].chunks_non_atomic()[0].text, 'old')
        self.assertEqual(self.texts(), [])

    def test_insert_branch_events_have_no_removed_ids(self):
        before, after = [], []
        self.subscribe(self.kernel, 'before_kernel_replace_messages_by_meta_atomic', before.append)
        self.subscribe(self.kernel, 'after_kernel_replace_messages_by_meta_atomic', after.append)
        self.replace((tagged('P', 'p'),), stop_when_key_not_found=False, insert_at=0)
        self.assertEqual((len(before), len(after)), (1, 1))
        self.assertEqual(tuple(after[0].removed_ids), ())
        self.assertEqual(len(after[0].message_ids), 1)

    def test_nothing_found_without_insert_emits_nothing(self):
        after = []
        self.subscribe(self.kernel, 'after_kernel_replace_messages_by_meta_atomic', after.append)
        self.replace((tagged('P', 'p'),), stop_when_key_not_found=False)
        self.assertEqual(after, [])

    def test_parallel_installs_leave_exactly_one_pack(self):
        self.add(text_message('x'))

        def install(index):
            for round_ in range(20):
                self.replace((tagged(f'{index}.{round_}', 'p'),), stop_when_key_not_found=False, insert_at=0)
        threads = [threading.Thread(target=install, args=(index,)) for index in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        texts = self.texts()
        self.assertEqual(len(texts), 2, f'ровно одна пачка и «x»: {texts}')
        self.assertEqual(texts[1], 'x')
