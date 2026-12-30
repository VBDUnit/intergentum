# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля ролей, часть «стоковые роли» (навык `roles` §11–§12): стоковая роль `concierge` — файл роли по
формату; права — ровно на тулы консьержа, у каждого права ограничены все аргументы тула (имена — по регистрациям
тулов); каждое ограничение — дерево движка ядра; писать консьерж может только вниз — обычным `send_message` «мой
потомок» (решения владельца 04.11: он верхняя роль, родитель — окно интерфейса; комната-ребёнок — жилец его комнаты,
письмо доходит до её корня, межкомнатный близнец не нужен). Конвенцию ролей судит
линтер ролей и навыков (`tests/lint/test_role_convention.py`). Консьерж модель субагентам не выбирает: `provider`, `model`, `generation_params` у него не разрешены."""
import os

from tests.stand.roles._support import BASIC_TOOLS, GUI, MODULE, NET, SOURCE_DIR, RolesStandCase

CONCIERGE = os.path.join(SOURCE_DIR, '.roles', 'concierge.md')
#: Аргументы тулов консьержа — по их регистрациям (`modules/roles/tools/agents.py`, `agent_room.py`,
#: `modules/basic_tools/tools/deliver.py`, `parent.py`, `tree.py`, `modules/inference/tools/finish_task.py`,
#: `modules/gui/tools/ask_user.py`).
EXPECTED = {
    'list_dir': {'max_line_length', 'path', 'max_depth', 'filter', 'format', 'max_lines'},
    'get_file_info': {'path', 'format', 'context'},
    'read_file': {'mode', 'path', 'max_len', 'line_numbers', 'context', 'stamp', 'encoding', 'format'},
    'read_file_lines': {'context', 'start_line', 'end_line', 'path', 'from_line', 'to_line', 'line_numbers',
                        'encoding', 'offset', 'limit'},
    'read_binary_file': {'path', 'context'},
    'search_files': {'query', 'path', 'scope', 'mode', 'include', 'max_results', 'context_lines', 'context'},
    'read_file_part': {'path', 'context', 'encoding', 'from_percent', 'len_percent'},
    'get_markdown_toc': {'path', 'context', 'encoding', 'max_level'},
    'read_markdown_section': {'path', 'context', 'encoding', 'section', 'line_numbers'},
    'read_multiple_files': {'paths', 'max_len_each', 'context', 'encoding'},
    'describe_tool': {'name', 'section'},
    'calculate': {'expression', 'inputs', 'context'},
    'create_agent': {'role', 'task', 'attachments'},
    'create_agent_room': {'role', 'task', 'attachments', 'isolation'},
    'send_message': {'target_activity_id', 'text', 'chunks', 'variants'},
    'list_descendants': {'max_generations', 'agents', 'tools', 'rooms'},
    'ask_user': {'question', 'variants'},
    'run_in_background': set(),
    'get_generation_stats': {'context'},
    # Статичные графы (письма модуля графов 02.11–03.11): навык и сам тул.
    'load_skill': {'skill_name'},
    'static_graph': {'graph', 'task'},
}
#: Утверждения модулей, которых этот стенд не грузит (графы, файлы): такие деревья строго, со всеми модулями и на примерах, проверяет
#: стенд прав (`tests/stand/rights/scenario_stock_rights.py`).
FOREIGN_ASSERTIONS = ('graphs.', 'path.', 'gui.')
NOT_GIVEN = {'provider', 'model', 'generation_params'}


class ConciergeRoleTest(RolesStandCase):
    TABLE = {MODULE: {'critical': True}, BASIC_TOOLS: {'critical': True}, NET: {'critical': True}, GUI: {'critical': True}}

    def role(self):
        with open(CONCIERGE, encoding='utf-8') as stream:
            return self.code('rolefile').parse(self.code('state').CTX, stream.read())

    async def test_header(self):
        role = self.role()
        self.assertEqual(role.name, 'concierge')
        self.assertEqual(set(role.titles), {'ru', 'en'})
        self.assertEqual(set(role.description), {'ru', 'en'})
        words = len(role.description['en'].split())
        self.assertTrue(25 <= words <= 60, f'описание — 25–60 слов, сейчас {words}')
        self.assertEqual(role.deny, ())

    async def test_rights_cover_every_argument_of_the_tools(self):
        rights = {right['tool']: set(right.get('arguments', {})) for right in self.role().tools}
        self.assertEqual(rights, EXPECTED)
        for tool in ('create_agent', 'create_agent_room'):
            self.assertFalse(rights[tool] & NOT_GIVEN, 'модель субагентам консьерж не выбирает')

    async def test_every_constraint_is_a_tree_of_the_kernel(self):
        rules = self.kernel.rules
        for right in self.role().tools:
            for name, argument in right.get('arguments', {}).items():
                with self.subTest(tool=right['tool'], argument=name):
                    if any(prefix in argument['constraint'] for prefix in FOREIGN_ASSERTIONS):
                        continue
                    tree = rules.kernel_parse_assertion_tree_non_atomic(argument['constraint'], format='yaml',
                                                                        strict=True)
                    self.assertEqual(tree.issues, (), f'{right["tool"]}.{name}: {tree.issues}')

    async def test_writes_only_down(self):
        rights = {right['tool']: right for right in self.role().tools}
        down = rights['send_message']['arguments']['target_activity_id']['constraint']
        self.assertIn('activity.is_nearest_child_agent_of_caller', down)
        self.assertNotIn('parent', down, 'предок консьержа — окно: писать ему незачем')
        self.assertNotIn('across_rooms', down, 'комната-ребёнок — жилец его комнаты: сквозь комнаты не нужно')
        self.assertNotIn('send_message_interroom', rights, 'межкомнатный близнец консьержу не нужен')
        self.assertNotIn('get_alive_parent_id', rights, 'верхняя роль: родитель — окно интерфейса, не агент')

    async def test_builds(self):
        # Стенд перед каждым тестом очищает `.roles` модуля ролей — стоковая роль кладётся туда, как в поставке. Базовых
        # тулов и инференса на стенде нет: о праве на незарегистрированный тул модуль ролей честно предупреждает.
        self.allow_loud('roles.unknown_tool_in_role')
        with open(CONCIERGE, encoding='utf-8') as stream:
            self.put_role('concierge.md', stream.read(), folder=self.own_shelf)
        messages = await self.call_async('roles_build', 'concierge')
        self.assertTrue(messages)
        prose = '\n'.join(chunk.text for msg in messages for chunk in msg.chunks_non_atomic())
        self.assertNotIn('A worker can access additional MCP tools', prose)

    async def test_worker_requires_mcp_module_for_mcp_skill(self):
        self.allow_loud('roles.unknown_tool_in_role', 'roles.role_file_invalid')
        worker = os.path.join(SOURCE_DIR, '.roles', 'worker.md')
        with open(worker, encoding='utf-8') as stream:
            source = stream.read()
        self.put_role('worker.md', source, folder=self.own_shelf)
        ctx = self.code('state').CTX
        worker = self.code('rolefile').parse(ctx, source)
        grant = next(right for right in worker.tools if right['tool'] == 'load_skill')
        tree = ctx.kernel_parse_assertion_tree_non_atomic(grant['arguments']['skill_name']['constraint'],
                                                          'yaml', strict=True)
        self.assertIs(await ctx.kernel_check_assertion_tree_async(tree, 'files'), True)
        self.assertIsNot(await ctx.kernel_check_assertion_tree_async(tree, 'mcp'), True)
        messages = await self.call_async('roles_build', 'worker')
        prose = '\n'.join(chunk.text for msg in messages for chunk in msg.chunks_non_atomic())
        self.assertNotIn('When external MCP tools would help', prose)


CONSULTANT = os.path.join(SOURCE_DIR, '.roles', 'consultant.md')
#: Консультант (решение владельца 09.11): читает документацию установки, пишет только в рабочую папку, веба нет.
CONSULTANT_TOOLS = {'list_dir', 'read_binary_file', 'search_files', 'read_file_lines', 'write_file', 'load_skill',
                    'get_alive_parent_id', 'send_message', 'finish_task', 'describe_tool'}


class ConsultantRoleTest(RolesStandCase):
    TABLE = {MODULE: {'critical': True}, BASIC_TOOLS: {'critical': True}}

    def role(self):
        with open(CONSULTANT, encoding='utf-8') as stream:
            return self.code('rolefile').parse(self.code('state').CTX, stream.read())

    def rights(self):
        return {right['tool']: right for right in self.role().tools}

    async def test_header_and_tools(self):
        role = self.role()
        self.assertEqual(role.name, 'consultant')
        self.assertEqual(set(role.description), {'ru', 'en'})
        self.assertEqual(set(self.rights()), CONSULTANT_TOOLS)
        self.assertFalse(set(self.rights()) & {'fetch', 'web_search', 'open', 'run_python_full',
                                               'run_shell_command_full', 'create_agent'}, 'веба и настоящих дверей нет')

    async def test_every_constraint_is_a_tree_of_the_kernel(self):
        rules = self.kernel.rules
        for right in self.role().tools:
            for name, argument in right.get('arguments', {}).items():
                with self.subTest(tool=right['tool'], argument=name):
                    if any(prefix in argument['constraint'] for prefix in FOREIGN_ASSERTIONS):
                        continue
                    tree = rules.kernel_parse_assertion_tree_non_atomic(argument['constraint'], format='yaml',
                                                                        strict=True)
                    self.assertEqual(tree.issues, (), f'{right["tool"]}.{name}: {tree.issues}')

    async def test_docs_are_read_only_and_writing_stays_in_the_working_folder(self):
        rights = self.rights()
        for tool in ('read_file_lines', 'search_files'):
            path = rights[tool]['arguments']['path']['constraint']
            self.assertIn('kernel_local_launch_dir', path, tool)
            self.assertIn('docs_', path, tool)
        write = rights['write_file']['arguments']['path']['constraint']
        self.assertNotIn('kernel_local_launch_dir', write, 'запись — только рабочая папка')

    async def test_asks_only_its_creator(self):
        target = self.rights()['send_message']['arguments']['target_activity_id']['constraint']
        self.assertIn('activity.is_nearest_parent_agent_of_caller', target)


SKILL_AUTHOR = os.path.join(SOURCE_DIR, '.roles', 'skill_author.md')
#: Обязательные строки мира (ТЗ контракта вызова §6, решения владельца 03.11) — проза ролей, пробелы схлопнуты.
END_OF_TURN = ('A reply of yours without a tool call ends your turn: you sleep until a new message comes. To an agent '
               'you speak only with send_message; plain text is seen by the human only.')
SENDER = 'A message from another agent starts with "From: <id>"; a message without it is from the human.'
MOUNTS = '/mnt/attachments_in_feed_as_files/<your id>/'
FINISH = 'When done, call finish_task.'
#: Ключи отчёта строками «КЛЮЧ:» — сняты: отчёт разделами Markdown.
OLD_REPORT_KEYS = ('STATUS', 'EVIDENCE', 'ARTIFACTS', 'NOT_DONE', 'OPEN_ISSUES', 'OUTPUT:')


class StockProseTest(RolesStandCase):
    """ТЗ контракта вызова §6: в прозе стоковых ролей модуля — конец хода, подпись отправителя, лентовые точки (у ролей с
    файловыми тулами), у субагента — finish_task; отчёт — разделами Markdown, без строк «КЛЮЧ:»."""

    @staticmethod
    def prose(path):
        with open(path, encoding='utf-8') as stream:
            text = stream.read()
        return ' '.join(text.split('\n---\n', 1)[1].split())

    async def test_concierge_knows_the_world(self):
        prose = self.prose(CONCIERGE)
        # лентовые точки (MOUNTS) — в навыке `files`, не в роли: файловых тулов у консьержа нет (раскладка 05.11)
        for line in (END_OF_TURN, SENDER, '## Status', '## Evidence', '## Artifacts'):
            self.assertIn(line, prose)
        for key in OLD_REPORT_KEYS:
            self.assertNotIn(key, prose)

    async def test_skill_author_knows_the_world_and_finishes(self):
        prose = self.prose(SKILL_AUTHOR)
        for line in (END_OF_TURN, SENDER, MOUNTS, FINISH, '## Status', '## Evidence'):
            self.assertIn(line, prose)
        for key in OLD_REPORT_KEYS:
            self.assertNotIn(key, prose)
