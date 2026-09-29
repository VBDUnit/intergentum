# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.7 §3.8: N потоков мутируют одну ленту атомарно и читают выборками — ни одного порванного чтения; мета под
тысячей инкрементов сходится. Тысяча потоков — только под `--slow` (soak); здесь — десятки."""
import traceback

from kernel.entities.meta import AREA_GLOBAL, Meta
from sync.threads import spawn_thread
from tests.contract.kernel.data_units._support import UnitsContractCase, as_module, text_message
from tests.contract.sync._support import deadline_sanity

#: Потоков в быстром стрессе — 16: гонки видны уже на десятке, а тысяча — soak под `--slow`.
THREADS = 16
#: Операций на поток: 40 добавлений и удалений — секунды на CI.
OPS = 40


class FeedStressTest(UnitsContractCase):
    def test_concurrent_mutations_and_selections_never_tear(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        _, root = self.room(kernel)
        errors = []

        def writer(index):
            try:
                with as_module(f'w{index}'):
                    mine = []
                    for i in range(OPS):
                        mine.append(acts.kernel_add_message_atomic(root, text_message(f'{index}:{i}')))
                        if i % 3 == 2:
                            acts.kernel_remove_message_atomic(root, mine.pop(0))
                        selection = acts.kernel_get_feed_messages_non_atomic(root, 0, 10_000)
                        for message in selection:
                            if not message.chunks_non_atomic() or message.change_counter < 0:
                                raise AssertionError('порванное чтение')
                        length = acts.kernel_get_feed_length_atomic(root)
                        if length < 0:
                            raise AssertionError('отрицательная длина')
            except BaseException:               # тест: собираем, чтобы упасть с диагностикой в главном потоке
                errors.append(traceback.format_exc())
                raise
        handles = [spawn_thread(writer, sanity=deadline_sanity(), name=f'feed-writer-{i}', args=(i,))
                   for i in range(THREADS)]
        for handle in handles:
            handle.join(deadline_sanity())
        self.assertEqual(errors, [])
        expected = THREADS * (OPS - OPS // 3) + 1               # плюс первое сообщение комнаты от ядра
        self.assertEqual(acts.kernel_get_feed_length_atomic(root), expected)
        snapshot = acts.kernel_get_feed_snapshot_non_atomic(root)
        self.assertEqual(len(snapshot.messages), expected)
        self.assertEqual(len({m.id for m in snapshot.messages}), expected, 'дубликатов нет')

    def test_meta_converges_under_a_thousand_increments(self):
        kernel = self.make_units_kernel()
        meta = Meta()
        per_thread = 1000 // THREADS + 1

        def bump():
            with as_module('c'):
                for _ in range(per_thread):
                    meta.increment(AREA_GLOBAL, 'n')
        handles = [spawn_thread(bump, sanity=deadline_sanity(), name=f'meta-bump-{i}') for i in range(THREADS)]
        for handle in handles:
            handle.join(deadline_sanity())
        with as_module('c'):
            self.assertEqual(meta.get(AREA_GLOBAL, 'n'), THREADS * per_thread)
        self.assertTrue(kernel.is_alive())
