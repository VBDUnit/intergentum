# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля ролей, часть «файл роли» (ТЗ 2.5 §2.3): шапка строгим YAML ядра между `---`, английские ключи, имя по
конвенции, `titles` и `description` — словари языков с обязательными `ru` и `en`; права без `description`; всё прочее —
файл не роль, с причиной."""
from tests.stand.roles._support import RolesStandCase, role_text

RIGHT = '''tools:
  - tool: finish_task
    taboo_kept:
      - untrusted
    arguments:
      result:
        constraint: |
          assert: const.true
'''


class RoleFileTest(RolesStandCase):
    def parse(self, text):
        return self.code('rolefile').parse(self.code('state').CTX, text)

    def refused(self, text):
        rolefile = self.code('rolefile')
        with self.assertRaises(rolefile.RoleFileError) as caught:
            self.parse(text)
        self.assertTrue(str(caught.exception), 'причина словами')
        return str(caught.exception)

    async def test_fields(self):
        role = self.parse(role_text('coding.python', tools=RIGHT, deny=('run_shell',), prose='You write Python.\n'))
        self.assertEqual(role.name, 'coding.python')
        self.assertEqual(role.titles, {'ru': 'Роль coding.python', 'en': 'Role coding.python'})
        self.assertEqual(role.description['en'], 'Description of coding.python')
        self.assertIs(role.task_in_prose, False)
        self.assertEqual(len(role.tools), 1)
        self.assertEqual(role.tools[0]['tool'], 'finish_task')
        self.assertEqual(role.tools[0]['arguments']['result']['constraint'], 'assert: const.true\n')
        self.assertEqual(role.deny, ('run_shell',))
        self.assertEqual(role.prose, 'You write Python.\n')

    async def test_marker_tracks_conditional_signature_without_granting_values(self):
        from types import SimpleNamespace
        tool = SimpleNamespace(arguments=(), meta=(('roles.conditional_optional_arguments', ('shell',)),
                                                   ('roles.required_grant_constraints', ('attachments',))))
        ctx = SimpleNamespace(kernel_find_tool_atomic=lambda name, aliases: (tool, None))
        parser = self.code('rolefile')
        def prepare(name, field):
            return parser.check_right(ctx, {'tool': 'example', 'arguments': {name: field}}, 0)

        self.assertEqual(prepare('shell', {'grant': 'none'})['arguments'], {})
        tool.arguments = tuple(SimpleNamespace(name=name, optional=optional)
                               for name, optional in [('shell', True), ('command', False), ('attachments', True)])
        self.assertEqual(prepare('shell', {'grant': 'none'})['arguments'], {})
        for name in ('command', 'typo', 'attachments'):
            with self.subTest(name=name), self.assertRaises(parser.RoleFileError):
                prepare(name, {'grant': 'none'})
        for field in ({'grant': False}, {'grant': 'none', 'uses': []}, {'grant': 'none', 'constraint': 'a'}):
            with self.subTest(field=field), self.assertRaises(parser.RoleFileError):
                prepare('shell', field)

    async def test_minimal_role_has_no_rights(self):
        role = self.parse(role_text('coding'))
        self.assertEqual((role.tools, role.deny), ((), ()))

    async def test_task_in_prose(self):
        self.assertIs(self.parse(role_text('coding', extra='task_in_prose: true')).task_in_prose, True)

    async def test_extra_languages_are_kept(self):
        role = self.parse(role_text('coding', titles={'ru': 'Код', 'en': 'Code', 'de': 'Kode'}))
        self.assertEqual(role.titles['de'], 'Kode')

    async def test_unknown_header_key(self):
        self.assertIn('skills', self.refused(role_text('coding', extra='skills:\n  - x')))

    async def test_required_languages(self):
        self.refused(role_text('coding', titles={'en': 'Code'}))
        self.refused(role_text('coding', description={'ru': 'Код'}))
        self.refused(role_text('coding').replace('titles:\n  ru: Роль coding\n  en: Role coding\n', ''))

    async def test_name_by_convention(self):
        self.refused(role_text('coding..python'))
        self.refused(role_text('1coding'))
        self.refused(role_text('coding').replace('name: coding\n', ''))

    async def test_broken_yaml(self):
        self.refused(role_text('coding', extra='deny: &a x'))

    async def test_no_header(self):
        self.refused('You are a role without a header.\n')
        self.refused('---\nname: coding\n')

    async def test_right_shape(self):
        self.refused(role_text('coding', tools='tools:\n  - tool: finish_task\n    description: |\n      text\n'))
        self.refused(role_text('coding', tools='tools:\n  - taboo_kept:\n      - untrusted\n'))
        self.refused(role_text('coding', tools='tools: finish_task'))
        self.refused(role_text('coding', extra='deny: run_shell'))
        self.refused(role_text('coding', extra='task_in_prose: maybe'))
