# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утилиты ядра «маска имени» и «сходство строк» (арх 040 §6.3; решение владельца 23.10): двери для модулей поверх
либ `kernel.lib.wildcards` и `kernel.lib.similarity` — чистые операции: замка не берут, зовутся из-под замка и из
чужого потока, есть в `ModuleContext`. Сами алгоритмы — unit-тесты либ (`tests/unit/kernel`)."""
import threading

from kernel.atomic import in_atomic_operation
from kernel.modules.context import ModuleContext
from tests.contract.kernel.text_render_and_fs._support import RenderContractCase

DOORS = ('kernel_match_wildcard_atomic', 'kernel_edit_distance_atomic', 'kernel_string_similarity_atomic')


class TextUtilitiesTest(RenderContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_render_kernel()

    def calls(self):
        kernel = self.kernel
        return (kernel.kernel_match_wildcard_atomic('*.[ch]', 'main.c', classes=True),
                kernel.kernel_match_wildcard_atomic('*.[ch]', 'main.c'),
                kernel.kernel_edit_distance_atomic('retrun', 'return', transpositions=True),
                kernel.kernel_edit_distance_atomic('kitten', 'sitting', limit=1),
                round(kernel.kernel_string_similarity_atomic('config.yaml', 'confg.yaml'), 3),
                in_atomic_operation())

    def test_answers(self):
        self.assertEqual(self.calls(), (True, False, 1, 2, 0.909, False))

    def test_callable_under_the_lock_and_from_a_foreign_thread_while_it_is_held(self):
        with self.kernel.lock.held('test.hold', self.kernel.lock.default_sanity, None):
            self.assertEqual(self.calls()[:5], (True, False, 1, 2, 0.909))
        held, release, done = threading.Event(), threading.Event(), threading.Event()
        seen = []

        def holder():
            with self.kernel.lock.held('test.hold', self.kernel.lock.default_sanity, None):
                held.set()
                release.wait(5)

        def call():
            seen.append(self.calls())
            done.set()

        thread = threading.Thread(target=holder)
        thread.start()
        try:
            self.assertTrue(held.wait(5))
            caller = threading.Thread(target=call)
            caller.start()
            self.assertTrue(done.wait(2), 'утилита ждала замок, которого брать не должна')
            caller.join(2)
            self.assertEqual(seen, [(True, False, 1, 2, 0.909, False)])
        finally:
            release.set()
            thread.join(5)

    def test_doors_of_the_module_context(self):
        for name in DOORS:
            self.assertTrue(hasattr(ModuleContext, name), name)
