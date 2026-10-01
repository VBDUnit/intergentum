# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`Feed` полон для менеджера активностей (ревизия 1.1–1.10, этап 5, F-16; арх 040 §3.0): доступ по индексу — метод
ленты; менеджер не обращается к её внутренним коллекциям."""
import inspect

from kernel.activities import manager as activities_manager
from kernel.entities.feed import Feed
from tests.contract.kernel.data_units._support import UnitsContractCase, as_module, text_message


class FeedApiTest(UnitsContractCase):
    def test_try_get_at_returns_message_by_index_or_not_found(self):
        self.make_units_kernel()                      # сообщениям нужно время — его даёт акт ядра
        feed = Feed('test')
        first, second = text_message('1'), text_message('2')
        feed._insert(None, first)
        feed._insert(None, second)
        self.assertEqual(feed.try_get_at(0), (True, first))
        self.assertEqual(feed.try_get_at(1), (True, second))
        self.assertEqual(feed.try_get_at(2), (False, None))
        self.assertEqual(feed.try_get_at(-1), (True, second))

    def test_manager_reads_by_index_through_the_feed_method(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        _, root = self.room(kernel)
        with as_module('a'):
            first = acts.kernel_add_message_atomic(root, text_message('1'))
            acts.kernel_add_message_atomic(root, text_message('2'))
            self.assertEqual(acts.kernel_get_message_at_atomic(root, 0).id, first)

    def test_manager_source_does_not_touch_feed_internals(self):
        source = inspect.getsource(activities_manager)
        for private in ('_feed._order', '_feed._by_id', '_meta_matches', 'or True'):
            self.assertNotIn(private, source, private)
