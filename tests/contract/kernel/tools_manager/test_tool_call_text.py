# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Генератор текста вызова тула — `kernel_generate_tool_call_text_atomic` (ТЗ `TZ_kernel_tool_call_text`, решение
архитектора 20.10): чистая утилита ядра — эталонный текст вызова и ничего больше. Замка не берёт (`@pure_operation`),
лент и реестров не трогает, секреты не заглушает; сообщение в ленту кладёт вызывающий обычной дверью."""
import threading

from kernel.atomic import in_atomic_operation
from kernel.entities.activity import ToolLaunchParams
from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import ChunkId
from kernel.lib import strict_yaml
from kernel.modules.context import ModuleContext
from tests.contract.kernel.tools_manager._support import ToolsContractCase

CHUNK_ID = 'chunk_cherry_1314223481_k9x_blue_orange__ZGF0YQ'


class ToolCallTextTest(ToolsContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_tools_kernel()

    def text(self, *args, **kwargs):
        return self.kernel.kernel_generate_tool_call_text_atomic(*args, **kwargs)

    def test_reference_yaml_lane(self):
        chunk = TextChunk('x', extension='csv', identifier=ChunkId(CHUNK_ID))
        text = self.text('read_file', (('path', '/a'), ('note', 'l1\nl2'), ('files', (chunk,))))
        self.assertEqual(text, 'tool: read_file\npath: /a\nnote: |-\n  l1\n  l2\nfiles: data.csv')
        self.assertEqual(strict_yaml.loads(text), [{'tool': 'read_file', 'path': '/a', 'note': 'l1\nl2',
                                                     'files': 'data.csv'}])

    def test_dict_and_pairs_print_the_same(self):
        self.assertEqual(self.text('t', {'a': '1', 'b': 'two'}), self.text('t', (('a', '1'), ('b', 'two'))))
        self.assertEqual(self.text('noop', ()), 'tool: noop')

    def test_payload_and_chain_are_next_documents(self):
        inner = ToolLaunchParams('download', (('url', 'http://h/x'),))
        outer = ToolLaunchParams('retry', (('times', '3'), ('tool', inner)))
        text = self.text('run_in_background', (), payload=outer)
        self.assertEqual(text, 'tool: run_in_background\n---\ntool: retry\ntimes: 3\n---\ntool: download\nurl: http://h/x')

    def test_bad_shape_is_refused(self):
        payload = ToolLaunchParams('download', (('url', 'http://h/x'),))
        for args, kwargs in (((('t', (('tool', payload),))), {}), (('t', (('a', 1),)), {}), (('t', ()), {'payload': 'x'}),
                             (('', ()), {})):
            with self.subTest(args=args), self.assertRaises(TypeError):
                self.text(*args, **kwargs)

    def test_secrets_are_not_touched(self):
        self.assertEqual(strict_yaml.loads(self.text('login', {'user': 'bob', 'password': 'pw'})),
                         [{'tool': 'login', 'user': 'bob', 'password': 'pw'}])

    def test_takes_no_lock(self):
        """Генератор зовётся, пока замок ядра держит другой поток, и не становится атомарной операцией."""
        held = threading.Event()
        release = threading.Event()

        def holder():
            with self.kernel.lock.held('test.hold', self.kernel.lock.default_sanity, None):
                held.set()
                release.wait(5)
        thread = threading.Thread(target=holder)
        thread.start()
        try:
            self.assertTrue(held.wait(5))
            seen = []
            done = threading.Event()

            def call():
                seen.append((self.text('t', {'a': '1'}), in_atomic_operation()))
                done.set()
            caller = threading.Thread(target=call)
            caller.start()
            self.assertTrue(done.wait(2), 'генератор ждал замок, которого брать не должен')
            caller.join(2)
            self.assertEqual(seen, [('tool: t\na: 1', False)])
        finally:
            release.set()
            thread.join(5)

    def test_callable_under_the_lock(self):
        with self.kernel.lock.held('test.hold', self.kernel.lock.default_sanity, None):
            self.assertEqual(self.text('t', ()), 'tool: t')

    def test_modules_have_a_context_door(self):
        self.assertTrue(callable(getattr(ModuleContext, 'kernel_generate_tool_call_text_atomic', None)))


class OldPrintDoorsGoneTest(ToolsContractCase):
    """Шаг 3 ТЗ: печати вызова тула в ядре больше нет — ни двери «напечатать в ленту» с её парой событий, ни
    неатомарной печати текста; сообщение-вызов кладут обычными дверями добавления и правки."""

    def test_doors_and_events_are_gone(self):
        from kernel.activities import MESSAGE_ADDED_EVENTS
        from kernel.entities.activity import AgentActivity
        kernel = self.make_tools_kernel()
        for owner in (kernel.activities, kernel.tools, ModuleContext):
            for name in ('kernel_add_tool_call_message_atomic', 'kernel_format_tool_call_non_atomic'):
                self.assertFalse(hasattr(owner, name), f'{type(owner).__name__}.{name}')
        self.assertFalse(hasattr(AgentActivity, 'add_tool_call_message_atomic'))
        self.assertNotIn('after_kernel_add_tool_call_message_atomic', MESSAGE_ADDED_EVENTS)
        names = {kind.name for kind in kernel.events.kernel_get_event_kinds_atomic()}
        self.assertNotIn('after_kernel_add_tool_call_message_atomic', names)
