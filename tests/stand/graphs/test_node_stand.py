# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Узел-программа (ТЗ graphs §3, §10 п.3) на поддельном `calculate` стенда: письмо → вызов тула исполнения в ленте
узла (распознаватель, пересылка — настоящие) → чанк `script_output` → `send_message` адресату. Программа поддельного
тула — шаблон `str.format` с `message` и `sender` из `inputs`."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from tests.contract.kernel.tools_manager._support import A
from tests.stand.graphs._support import TESTER, GraphsStandCase, as_module


class NodeTest(GraphsStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.runs = []
        kernel = self.kernel

        async def calculate(expression, inputs=None, context=None):
            values = kernel.kernel_load_yaml_non_atomic(inputs) if inputs else {}
            self.runs.append(values)
            me = kernel.tools.kernel_get_current_activity_atomic()
            header = TextChunk('Результат:')
            value = TextChunk(expression.format(**values))
            with as_module(TESTER):
                value.meta.set(AREA_GLOBAL, 'script_output', 'value')
                kernel.activities.kernel_add_message_atomic(me.id, Message((header, value), author=me.id))
            return None

        self.register(kernel, 'calculate', calculate, (A('expression'), A('inputs', optional=True),
                                                       A('context', optional=True)), external=True)
        self.a, self.b = self.agent(), self.agent()

    async def start_node(self, script):
        node = self.launch(self.kernel, self.root, 'script_node_python_simple', (('script', script),))
        ok = await self.wait_for(lambda: self.allowed(node, 'calculate', {'expression': 'x'}), 5)
        self.assertTrue(ok, 'узел не выдал себе право на тул исполнения')
        return node

    async def link(self, first, second, direction='both'):
        outcome = await self.tool(self.root, 'graph_add_edge', (('from_activity_id', first.value),
                                                                ('to_activity_id', second.value),
                                                                ('description', 'пиши'), ('direction', direction)))
        self.assertEqual(outcome.outcome, 'void', outcome.text)

    async def letter(self, sender, target, text):
        outcome = await self.tool(sender, 'send_message', (('target_activity_id', target.value), ('text', text)))
        self.assertEqual(outcome.outcome, 'result', outcome.text)

    def letters_to(self, activity_id):
        out = []
        for message in self.acts.kernel_get_feed_snapshot_non_atomic(activity_id).messages:
            letter = self.call_module('basic_tools', 'basic_tools_read_letter', message)
            if letter is not None:
                out.append(letter)
        return out

    async def test_one_line_answer_goes_back_to_sender(self):
        node = await self.start_node('эхо: {message}')
        await self.link(self.a, node)
        await self.letter(self.a, node, 'привет')
        ok = await self.wait_for(lambda: any(item['text'] == 'эхо: привет' for item in self.letters_to(self.a)), 10)
        self.assertTrue(ok, f'ответа узла нет: {self.texts(self.kernel, node)}')
        self.assertEqual(self.runs[0], {'message': 'привет', 'sender': self.a.value})

    async def test_first_line_is_addressee(self):
        node = await self.start_node(f'  {self.b.value.upper()} \t\n{{sender}} говорит: {{message}}')
        await self.link(self.a, node)
        await self.link(node, self.b, 'forward')
        await self.letter(self.a, node, 'дальше')
        ok = await self.wait_for(lambda: any(item['text'] == f'{self.a.value} говорит: дальше'
                                             for item in self.letters_to(self.b)), 10)
        self.assertTrue(ok, f'письмо не дошло до B: {self.texts(self.kernel, node)}')

    async def test_no_right_to_addressee_is_refused_and_node_lives(self):
        node = await self.start_node(f'{self.b.value}\nсекрет')
        await self.link(self.a, node, 'forward')
        await self.letter(self.a, node, 'раз')
        ok = await self.wait_for(lambda: any('send_message' in text for text in self.texts(self.kernel, node)[-3:]),
                                 10)
        self.assertTrue(ok)
        self.assertFalse(self.letters_to(self.b))
        self.assertTrue(self.acts.kernel_activity_exists_atomic(node))

    async def test_script_command_and_exit(self):
        node = await self.start_node('старое: {message}')
        await self.link(self.a, node)
        await self.letter(self.a, node, '/script новое: {message}')
        await self.letter(self.a, node, 'x')
        ok = await self.wait_for(lambda: any(item['text'] == 'новое: x' for item in self.letters_to(self.a)), 10)
        self.assertTrue(ok, f'{self.texts(self.kernel, node)}')
        await self.letter(self.a, node, '/exit')
        await self.wait_gone(self.kernel, node)

    async def test_rate_limit_holds_second_letter(self):
        limits = self.code('state').SETTINGS.limits
        limits.node_letters_per_minute = 1
        self._loud_allowed.add('graphs.node_rate_limited')
        try:
            node = await self.start_node('ответ: {message}')
            await self.link(self.a, node)
            await self.letter(self.a, node, 'один')
            await self.letter(self.a, node, 'два')
            ok = await self.wait_for(lambda: any(item['text'] == 'ответ: один' for item in self.letters_to(self.a)), 10)
            self.assertTrue(ok)
            ok = await self.wait_for(lambda: bool(self.notifications(self.kernel, code='graphs.node_rate_limited')), 10)
            self.assertTrue(ok, 'потолок отправок не сработал')
            self.assertFalse(any(item['text'] == 'ответ: два' for item in self.letters_to(self.a)))
        finally:
            limits.node_letters_per_minute = 60

    async def test_program_is_shown_for_the_view(self):
        node = await self.start_node('первая')
        await self.link(self.a, node)
        await self.letter(self.a, node, '/script\nвторая')
        ok = await self.wait_for(lambda: self.program_of(node) == 'вторая', 10)
        self.assertTrue(ok, self.texts(self.kernel, node))

    def program_of(self, node):
        last = None
        for message in self.acts.kernel_get_feed_snapshot_non_atomic(node).messages:
            for key, value in message.meta:
                if key.name == 'program' and key.owner == 'graphs':
                    last = value
        return last
