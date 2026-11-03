# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Узлы-команды (решения владельца 02.11–03.11) на поддельных `run_shell_command_full` и `run_process` стенда
(вывод — чанками с `script_output = stdout / stderr`, как у модуля настоящей оболочки): письмо — на stdin или
аргументами по строке после постоянных; `reply_with` выбирает поток; правило первой строки — то же, что у скриптов."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from tests.contract.kernel.tools_manager._support import A
from tests.stand.graphs._support import TESTER, GraphsStandCase, as_module


class CommandNodeTest(GraphsStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.calls = []
        kernel = self.kernel

        def answer(stdout, stderr):
            me = kernel.tools.kernel_get_current_activity_atomic()
            chunks = [TextChunk('Вывод:')]
            for stream, text in (('stdout', stdout), ('stderr', stderr)):
                if text:
                    chunk = TextChunk(text)
                    with as_module(TESTER):
                        chunk.meta.set(AREA_GLOBAL, 'script_output', stream)
                    chunks.append(chunk)
            with as_module(TESTER):
                kernel.activities.kernel_add_message_atomic(me.id, Message(tuple(chunks), author=me.id))

        async def run_shell_command_full(command, stdin=None, working_directory=None, file_hash=None, context=None):
            self.calls.append(('shell', command, stdin))
            answer(f'{command}: {stdin}', f'warn {stdin}')
            return None

        async def run_process(path, arguments=None, stdin=None, working_directory=None, context=None):
            argv = [line for line in (arguments or '').split('\n') if line]
            self.calls.append(('process', path, argv, stdin))
            answer(f'{path} {"|".join(argv)} {stdin or ""}'.strip(), '')
            return None

        self.register(kernel, 'run_shell_command_full', run_shell_command_full,
                      (A('command'), A('stdin', optional=True), A('working_directory', optional=True),
                       A('file_hash', optional=True), A('context', optional=True)), external=True)
        self.register(kernel, 'run_process', run_process,
                      (A('path'), A('arguments', optional=True), A('stdin', optional=True),
                       A('working_directory', optional=True), A('context', optional=True)), external=True)
        self.a = self.agent()

    async def start(self, tool, arguments):
        node = self.launch(self.kernel, self.root, tool, arguments)
        exec_tool = 'run_shell_command_full' if tool == 'command_node_shell_full' else 'run_process'
        ok = await self.wait_for(lambda: self.allowed(node, exec_tool, {'path': 'x', 'command': 'x'}) is not None and
                                 self.call_module('roles', 'roles_get_tool_grants_list', node), 5)
        self.assertTrue(ok)
        outcome = await self.tool(self.root, 'graph_add_edge', (('from_activity_id', self.a.value),
                                                                ('to_activity_id', node.value),
                                                                ('description', 'пиши'), ('direction', 'both')))
        self.assertEqual(outcome.outcome, 'void', outcome.text)
        return node

    async def letter(self, text, node):
        outcome = await self.tool(self.a, 'send_message', (('target_activity_id', node.value), ('text', text)))
        self.assertEqual(outcome.outcome, 'result', outcome.text)

    def letters(self):
        out = []
        for message in self.acts.kernel_get_feed_snapshot_non_atomic(self.a).messages:
            letter = self.call_module('basic_tools', 'basic_tools_read_letter', message)
            if letter is not None:
                out.append(letter['text'])
        return out

    async def test_shell_node_gets_letter_on_stdin_and_forwards_stdout(self):
        node = await self.start('command_node_shell_full', (('command', 'build'),))
        await self.letter('цель A', node)
        ok = await self.wait_for(lambda: 'build: цель A' in self.letters(), 10)
        self.assertTrue(ok, self.texts(self.kernel, node))
        self.assertEqual(self.calls[0], ('shell', 'build', 'цель A'))

    async def test_reply_with_stderr(self):
        node = await self.start('command_node_shell_full', (('command', 'build'), ('reply_with', 'stderr')))
        await self.letter('x', node)
        ok = await self.wait_for(lambda: 'warn x' in self.letters(), 10)
        self.assertTrue(ok, self.texts(self.kernel, node))

    async def test_process_node_appends_letter_lines_as_arguments(self):
        node = await self.start('command_node_process', (('path', '/usr/bin/ue4build'), ('arguments', 'Game.uproject'),
                                                         ('input', 'args')))
        await self.letter('-Development\r\n-Target "Win 64"', node)
        ok = await self.wait_for(lambda: bool(self.calls), 10)
        self.assertTrue(ok, self.texts(self.kernel, node))
        self.assertEqual(self.calls[0], ('process', '/usr/bin/ue4build',
                                         ['Game.uproject', '-Development', '-Target "Win 64"'], None))
        ok = await self.wait_for(lambda: any(text.startswith('/usr/bin/ue4build Game.uproject')
                                             for text in self.letters()), 10)
        self.assertTrue(ok, self.texts(self.kernel, node))

    async def test_process_node_stdin_mode(self):
        node = await self.start('command_node_process', (('path', 'wc'),))
        await self.letter('строка', node)
        ok = await self.wait_for(lambda: bool(self.calls), 10)
        self.assertTrue(ok, self.texts(self.kernel, node))
        self.assertEqual(self.calls[0], ('process', 'wc', [], 'строка'))

    async def test_bad_choice_is_refused(self):
        outcome = await self.tool(self.root, 'command_node_shell_full', (('command', 'x'), ('reply_with', 'both')))
        self.assertIn('reply_with', outcome.text)
