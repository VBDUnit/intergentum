# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля ролей, часть «стоковые роли» (навык `roles` §11–§12): стоковая роль `concierge` — файл роли по
формату; права — ровно на тулы консьержа, у каждого права ограничены все аргументы тула (имена — по регистрациям
тулов); каждое ограничение — дерево движка ядра; конвенция ролей соблюдена (узнать родителя, писать предку и
потомку). Консьерж модель субагентам не выбирает: `provider`, `model`, `generation_params` у него не разрешены."""
import os

from tests.stand.roles._support import SOURCE_DIR, RolesStandCase

CONCIERGE = os.path.join(SOURCE_DIR, '.roles', 'concierge.md')
#: Аргументы тулов консьержа — по их регистрациям (`modules/roles/tools/agents.py`, `agent_room.py`,
#: `modules/basic_tools/tools/deliver.py`, `parent.py`, `tree.py`, `modules/inference/tools/finish_task.py`,
#: `modules/gui/tools/ask_user.py`).
EXPECTED = {
    'create_agent': {'role', 'task', 'attachments', 'additional_roles'},
    'create_agent_room': {'role', 'task', 'attachments', 'additional_roles', 'isolation'},
    'send_message': {'target_activity_id', 'text', 'chunks', 'variants'},
    'send_message_interroom': {'target_activity_id', 'text', 'chunks', 'variants', 'wait_ack_sec'},
    'get_alive_parent_id': {'agents', 'tools'},
    'list_descendants': {'max_generations', 'agents', 'tools', 'rooms'},
    'ask_user': {'question', 'variants'},
    'finish_task': {'answer'},
    # Подсказки «себе» (ТЗ фазы 3 hints, решение владельца 02.11: консьерж и skill_author).
    'set_reminder': {'text', 'every', 'scope', 'times'},
    'remove_reminder': {'declaration_id'},
    'change_reminder': {'declaration_id', 'text', 'every', 'scope', 'times'},
    # Статичные графы (письма модуля графов 02.11–03.11): навык и сам тул.
    'load_skill': {'skill_name'},
    'static_graph': {'graph', 'task'},
    # Файлы — только рабочая папка и виртуальные носители (решение владельца 03.11).
    'list_files': {'path', 'filter', 'format', 'context'},
    'list_directories': {'path', 'filter', 'format', 'context'},
    'directory_tree': {'path', 'max_depth', 'max_entries', 'format', 'context'},
    'get_file_info': {'path', 'format', 'context'},
    'read_file': {'path', 'max_len', 'line_numbers', 'context', 'stamp', 'encoding'},
    'read_binary_file': {'path', 'context'},
    'write_file': {'path', 'text', 'expect', 'encoding'},
    'write_binary_file': {'path', 'content', 'expect'},
    'apply_diff': {'path', 'diff', 'dry_run', 'expect', 'encoding'},
    'create_directory': {'path'},
    'copy_file': {'source', 'destination', 'overwrite'},
    'move_file': {'source', 'destination'},
    'delete_file': {'path', 'recursive'},
    'list_virtual_disks': {'context'},
}
#: Утверждения модулей, которых этот стенд не грузит (графы, файлы): такие деревья строго, со всеми модулями и на примерах, проверяет
#: стенд прав (`tests/stand/rights/scenario_stock_rights.py`).
FOREIGN_ASSERTIONS = ('graphs.', 'path.')
NOT_GIVEN = {'provider', 'model', 'generation_params'}


class ConciergeRoleTest(RolesStandCase):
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

    async def test_convention_up_and_down(self):
        rights = {right['tool']: right for right in self.role().tools}
        up_and_down = rights['send_message']['arguments']['target_activity_id']['constraint']
        self.assertIn('activity.is_ancestor_of_caller', up_and_down)
        self.assertIn('activity.is_descendant_of_caller', up_and_down)
        into_rooms = rights['send_message_interroom']['arguments']['target_activity_id']['constraint']
        self.assertIn('activity.is_descendant_of_caller', into_rooms)
        self.assertIn('across_rooms: true', into_rooms, 'субагент в своей комнате — сквозь комнаты, только вниз')
        self.assertIn('get_alive_parent_id', rights)

    async def test_builds_without_a_convention_warning(self):
        # Стенд перед каждым тестом очищает `.roles` модуля ролей — стоковая роль кладётся туда, как в поставке. Базовых
        # тулов и инференса на стенде нет: о праве на незарегистрированный тул модуль ролей честно предупреждает.
        self.allow_loud('roles.unknown_tool_in_role')
        with open(CONCIERGE, encoding='utf-8') as stream:
            self.put_role('concierge.md', stream.read(), folder=self.own_shelf)
        await self.call_async('roles_build', 'concierge')
        loud = [n.payload for n in self.notifications(self.kernel, code='roles.convention')]
        self.assertEqual(loud, [], str(loud)[:1500])


SKILL_AUTHOR = os.path.join(SOURCE_DIR, '.roles', 'skill_author.md')
#: Обязательные строки мира (ТЗ контракта вызова §6, решения владельца 03.11) — проза ролей, пробелы схлопнуты.
END_OF_TURN = ('A reply of yours without a tool call ends your turn: you sleep until a new message comes. To an agent '
               'you speak only with send_message; plain text is seen by the human only.')
SENDER = 'A message from another agent starts with "From: <id>"; a message without it is from the human.'
MOUNTS = ('/mnt/feed — attachments of the feed that called you, read only; /mnt/results — what you put there comes '
          'back to you as an attachment; /mnt/temp — vanishes together with the tool call.')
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
        for line in (END_OF_TURN, SENDER, MOUNTS, '## Status', '## Evidence', '## Artifacts'):
            self.assertIn(line, prose)
        for key in OLD_REPORT_KEYS:
            self.assertNotIn(key, prose)

    async def test_skill_author_knows_the_world_and_finishes(self):
        prose = self.prose(SKILL_AUTHOR)
        for line in (END_OF_TURN, SENDER, MOUNTS, FINISH, '## Status', '## Evidence'):
            self.assertIn(line, prose)
        for key in OLD_REPORT_KEYS:
            self.assertNotIn(key, prose)
