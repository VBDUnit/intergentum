# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Граф целиком (ТЗ graphs §4, §10 п.4–5): `graph_io` в текущей комнате и `static_graph` в своей — узлы-программы на
поддельном `calculate`, задача идёт от корня по связям, ответ узла корню — ответ графа; без права вызвавшего на узел —
отказ, ничего не создано; битое описание — отказ."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from tests.stand.graphs._support import TESTER, GraphsStandCase, as_module

#: Наблюдатель — агент без связей и задачи (молчит): граф обязан содержать агента и не меньше двух узлов (решение
#: владельца 10.11); работу здесь делают узлы-программы на поддельном `calculate`.
WATCHER = '  - name: watcher\n    prompt: "Ты наблюдатель: молчи."\n'
GRAPH = '''
nodes:
  - name: up
    node: script_node_python_simple
    script: "{message}!"
''' + WATCHER + '''links:
  - between: ["{{self}}", up]
    direction: both
    description: задача и ответ
'''
AGENT_GRAPH = ('nodes:\n  - name: helper\n    prompt: "Ты помощник."\n' + WATCHER +
               'links:\n  - between: [helper, "{{self}}"]\n    description: итог\n')


class GraphTest(GraphsStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.fake_calculate()

    async def grant_root(self, tool):
        await self.call_module_async('roles', 'roles_set_tool_grant', self.root, tool,
                                     {'tool': tool, 'arguments': {name: {'constraint': 'assert: const.true'}
                                                                  for name in ('script', 'description')}}, 'add')

    async def test_graph_io_runs_task_and_answers(self):
        await self.grant_root('script_node_python_simple')
        outcome = await self.tool(self.root, 'graph_io', (('graph', GRAPH), ('task', 'привет')))
        self.assertEqual(outcome.text, 'привет!', self.texts(self.kernel, outcome.activity_id)
                         if self.acts.kernel_activity_exists_atomic(outcome.activity_id) else outcome)
        self.assertTrue(self.notifications(self.kernel, code='graphs.created'))

    async def test_program_addresses_the_graph_by_name(self):
        """Программа выбирает адресата по имени из `addresses`: корню — `self`, соседу — его имя из описания."""
        await self.grant_root('script_node_python_simple')
        graph = (
            'nodes:\n'
            '  - name: first\n    node: script_node_python_simple\n    script: "{addresses[second]}\\n{message}+1"\n'
            '  - name: second\n    node: script_node_python_simple\n    script: "{addresses[self]}\\n{message}+2"\n'
            + WATCHER +
            'links:\n'
            '  - between: ["{{self}}", first]\n    direction: forward\n    description: задача\n'
            '  - between: [first, second]\n    direction: forward\n    description: дальше\n'
            '  - between: [second, "{{self}}"]\n    direction: forward\n    description: ответ\n')
        outcome = await self.tool(self.root, 'graph_io', (('graph', graph), ('task', 'x')))
        self.assertEqual(outcome.text, 'x+1+2', outcome)
        names = set(self.runs[0]['addresses'])
        self.assertEqual(names, {'second'})
        self.assertEqual(set(self.runs[1]['addresses']), {'self'})

    async def test_static_graph_in_own_room(self):
        """Решения владельца 09.11: `static_graph` фоновый сам — отвечает сразу «запущен», а ответ графа приезжает
        вызвавшему эскалацией, когда комната умрёт (концепт 110 §7.1; без `run_in_background`)."""
        await self.grant_root('script_node_python_simple')
        outcome = await self.tool(self.root, 'static_graph', (('graph', GRAPH), ('task', 'мир')))
        self.assertIn('room_', outcome.text, outcome)
        self.assertNotIn('мир!', outcome.text, 'ответ графа — не ответ тула')
        arrived = await self.wait_for(lambda: any('мир!' in text for text in self.texts(self.kernel, self.root)), 20)
        self.assertTrue(arrived, self.texts(self.kernel, self.root))

    async def test_static_graph_forwards_attachments_from_final_letter(self):
        for text in ('Вердикт: ОК', ''):
            with self.subTest(text=text):
                previous = len(self.notifications(self.kernel, code='graphs.created'))
                launch = await self.tool(self.root, 'static_graph', (('graph', AGENT_GRAPH),))
                self.assertIn('room_', launch.text)
                self.assertTrue(await self.wait_for(
                    lambda: len(self.notifications(self.kernel, code='graphs.created')) > previous))
                created = self.notifications(self.kernel, code='graphs.created')[-1].payload
                for value in created['nodes'].values():
                    agent_id, _ = self.code('common').parse_id(value)
                    agent = self.acts.kernel_get_activity_atomic(agent_id)
                    self.assertFalse(agent.meta.has(AREA_GLOBAL, 'idle_guard.inactivity_expected'))
                root_id, _ = self.code('common').parse_id(created['root'])
                helper, _ = self.code('common').parse_id(created['nodes']['helper'])
                room_id = self.acts.kernel_get_activity_atomic(root_id).room_id

                with as_module(TESTER):
                    binary = self.acts.kernel_create_binary_chunk_from_bytes_atomic(b'illustrated story',
                                                                                    extension='docx')
                    attachments = (binary, TextChunk('Примечание к рассказу')) if text else (binary,)
                    self.acts.kernel_add_message_atomic(helper, Message(attachments, author=helper))
                    names = '\n'.join(chunk.visible_name for chunk in attachments)
                    arguments = (('target_activity_id', root_id.value), ('chunks', names))
                    if text:
                        arguments += (('text', text), ('variants', 'Принять\nВернуть'))
                    call = self.kernel.kernel_generate_tool_call_text_atomic('send_message', arguments)
                    self.acts.kernel_add_message_atomic(helper, Message((TextChunk(call),), author=helper))

                await self.wait_gone(self.kernel, room_id)
                delivered = [message for message in self.acts.kernel_get_feed_messages_non_atomic(self.root)
                             if message.meta.try_get(AREA_GLOBAL, 'inference.from') == (True, room_id.value)]
                self.assertEqual(len(delivered), 1)
                chunks = delivered[0].chunks_non_atomic()
                if text:
                    self.assertIsInstance(chunks[0], TextChunk)
                    self.assertEqual(chunks[0].text, text)
                    chunks = chunks[1:]
                self.assertEqual(chunks, attachments)

    async def test_descriptions_have_no_unescaped_keys(self):
        """Трасса `raleigh` 09.11: `{{self}}` двумя скобками в английском описании `static_graph` сборщик описаний
        ролей принимал за ключ подстановки, и агент видел «(not available)». Буквальные скобки — тройные."""
        import re
        graph = self.code('tools.graph')
        for descriptor, _body in graph.TOOLS:
            for language, text in descriptor['description'].items():
                with self.subTest(tool=descriptor['name'], language=language):
                    self.assertFalse(re.findall(r'(?<!\{)\{\{(?!\{)[a-z_]', text), text)

    async def test_graph_needs_no_rights_of_the_caller_on_its_nodes(self):
        """Решение владельца 03.11: от вызвавшего — только право на сам тул графа; узлы корень создаёт сам, id узлов
        несут хвост-имя из описания."""
        from kernel.entities.identifiers import custom_tail
        outcome = await self.tool(self.root, 'graph_io', (('graph', GRAPH), ('task', 'x')))
        self.assertEqual(outcome.text, 'x!', outcome)
        created = self.notifications(self.kernel, code='graphs.created')[0].payload['nodes']
        node_id = self.code('tools.graph').common.parse_id(created['up'])[0]
        self.assertEqual(custom_tail(node_id), 'up')

    async def test_one_node_or_no_agent_is_not_a_graph(self):
        """Решение владельца 10.11 (трасса `obsidian`: граф из одного узла-скрипта вместо запуска скрипта): узлов не
        меньше двух, агентов — хотя бы один; отказ объясняет, зачем граф и чем заменить."""
        await self.grant_root('script_node_python_simple')
        one = ('nodes:\n  - name: run\n    node: script_node_python_simple\n    script: "1"\n'
               'links:\n  - between: ["{{self}}", run]\n    direction: both\n    description: задача\n')
        two = one.replace('links:', '  - name: more\n    node: script_node_python_simple\n    script: "2"\nlinks:')
        for text, word in ((one, 'run_python'), (two, 'run_python')):
            with self.subTest(nodes=text.count('- name:')):
                outcome = await self.tool(self.root, 'static_graph', (('graph', text),))
                self.assertIn(word, outcome.text, outcome)
                self.assertNotIn('room_', outcome.text, 'комната не создана')
        self.assertFalse(self.notifications(self.kernel, code='graphs.created'))

    async def test_bad_description_is_refused(self):
        await self.grant_root('script_node_python_simple')
        outcome = await self.tool(self.root, 'graph_io', (('graph', 'nodes: [{name: a}, {name: a, role: x}]'),))
        self.assertIn('«a»', outcome.text)
        self.assertFalse(self.notifications(self.kernel, code='graphs.created'))

    async def test_agent_node_gets_projection_and_task_and_dies_with_graph(self):
        await self.call_module_async('roles', 'roles_set_tool_grant', self.root, 'create_agent',
                                     {'tool': 'create_agent', 'arguments': {'role': {'constraint': 'assert: const.true'}}},
                                     'add')
        graph = ('nodes:\n  - name: helper\n    prompt: "Ты помощник."\n    task: "Собери факты."\n' + WATCHER +
                 'links:\n  - between: ["{{self}}", helper]\n    direction: both\n    description: задача и ответ\n')
        root = self.launch(self.kernel, self.root, 'graph_io', (('graph', graph),))
        ok = await self.wait_for(lambda: bool(self.notifications(self.kernel, code='graphs.created')), 10)
        self.assertTrue(ok, self.texts(self.kernel, root))
        helper = self.code('tools.graph').common.parse_id(
            self.notifications(self.kernel, code='graphs.created')[0].payload['nodes']['helper'])[0]
        agent = self.acts.kernel_find_activity_atomic(helper)
        self.assertFalse(agent.meta.has(AREA_GLOBAL, 'idle_guard.inactivity_expected'))
        self.assertIn(root.value, self.channels(helper))
        self.assertTrue(any('Собери факты.' in text for text in self.texts(self.kernel, helper)))
        self.assertTrue(self.can_write(helper, root))
        with as_module(TESTER):
            await self.acts.kernel_delete_activity_async(root)
        ok = await self.wait_for(lambda: not self.acts.kernel_activity_exists_atomic(helper), 10)
        self.assertTrue(ok, 'узел-агент пережил граф')


class IndefiniteWaitTest(GraphsStandCase):
    GRAPHS_SETTINGS = 'allow_indefinite_agent_wait = true\n'

    async def test_static_graph_marks_each_agent_for_indefinite_wait(self):
        launch = await self.tool(self.root, 'static_graph', (('graph', AGENT_GRAPH),))
        self.assertIn('room_', launch.text)
        self.assertTrue(await self.wait_for(lambda: bool(self.notifications(self.kernel, code='graphs.created'))))
        created = self.notifications(self.kernel, code='graphs.created')[0].payload
        self.assertEqual(set(created['nodes']), {'helper', 'watcher'})
        for value in created['nodes'].values():
            agent_id, _ = self.code('common').parse_id(value)
            agent = self.acts.kernel_get_activity_atomic(agent_id)
            self.assertIs(agent.meta.get(AREA_GLOBAL, 'idle_guard.inactivity_expected'), True)
        root_id, _ = self.code('common').parse_id(created['root'])
        room_id = self.acts.kernel_get_activity_atomic(root_id).room_id
        helper, _ = self.code('common').parse_id(created['nodes']['helper'])
        with as_module(TESTER):
            call = self.kernel.kernel_generate_tool_call_text_atomic(
                'send_message', (('target_activity_id', root_id.value), ('text', 'Готово.')))
            self.acts.kernel_add_message_atomic(helper, Message((TextChunk(call),), author=helper))
        await self.wait_gone(self.kernel, room_id)
