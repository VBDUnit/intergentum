# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля ролей, часть «анонсы ролей» (ТЗ 2.5 §2.10; решения 22.10): описание `create_agent` несёт ключ
`{{role_announces}}`; отвечает резолвер модуля ролей (конвенция 060) — роли поиска, прогнанные деревом ограничения
аргумента `role` этого права: анонс ⇔ право по построению (приём `load_skill`, 110 §7.3). Резолвер на диск не ходит:
список ролей перечитывает сборка набора перед описаниями (решение 22.10). Анонс — адрес и описание на языке описаний."""
from kernel.modules import FUNCTION_NON_ATOMIC
from tests.stand.roles._support import MODULE, TESTER, RolesStandCase, as_module, role_text

GRANT = '''tools:
  - tool: create_agent
    arguments:
      role:
        constraint: |
{tree}
'''
CHILDREN = '          assert: roles.descendant_of\n          ancestor: coding\n          min_levels: 1\n          max_levels: 1'
ANY = '          assert: const.true'


class AnnouncesTest(RolesStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        for name in ('coding.python', 'coding.go', 'coding.python.messengers', 'testing'):
            self.put_role(f'{name}.md', role_text(name))

    def create_agent_description(self, messages):
        for message in messages:
            text = message.chunks_non_atomic()[0].text
            if text.startswith('tool: create_agent\n'):
                return self.kernel.kernel_parse_strict_yaml_non_atomic(text)[0]['description']
        self.fail('нет права на create_agent в наборе')

    async def build(self, tree):
        self.put_role('boss.md', role_text('coding', tools=GRANT.format(tree=tree)))
        return self.create_agent_description(await self.call_async('roles_build', 'coding'))

    async def test_announces_follow_the_constraint(self):
        text = await self.build(CHILDREN)
        self.assertIn('coding.python', text)
        self.assertIn('coding.go', text)
        self.assertIn('Description of coding.python', text)
        self.assertNotIn('coding.python.messengers', text, 'уровень 2 — не по праву')
        self.assertNotIn('testing', text)
        self.assertNotIn('{{', text)

    async def test_only_the_needed_branches_must_have_data(self):
        await self.build(ANY)
        info = self.tools.kernel_get_tool_info_atomic('create_agent')
        calls = []

        def cached(value):
            calls.append('sync')
            return True

        async def ask(value):
            calls.append('ask')
            return True

        def announced(*rules):
            parse = self.kernel.rules.kernel_parse_assertion_tree_non_atomic
            constraints = {'role': tuple((parse(source, 'structure', strict=True), uses) for source, uses in rules)}
            with as_module(TESTER):
                text = self.kernel.modules.kernel_call_module_function_non_atomic(
                    MODULE, 'roles_render_tool_description', info, 'en', constraints=constraints)
            return [line.split(':', 1)[0][2:] for line in text.splitlines() if line.startswith('- ')]

        with as_module(TESTER):
            self.kernel.rules.kernel_register_assertion_atomic(
                'stand.ask', cached, (), False, 'запрос решения', can_run_sync=lambda value: False, body_async=ask,
                prose={'ru': lambda params: 'подтверждение', 'en': lambda params: 'confirmation'})
        known = {'assert': 'str.value_in', 'values': ['coding.go']}
        choice = {'assert': 'dict.value_asserts', 'key': 'value', 'inner': known}
        for missing in ({'assert': 'stand.ask'}, {'assert': 'dict.has_key', 'key': 'task'},
                        {'assert': 'dict.value_asserts', 'key': 'task', 'inner': known},
                        {'assert': 'dict.size_in_range', 'min': 2, 'max': 2}):
            negated = {'assert': 'bool.not', 'inner': missing}
            self.assertEqual(announced((negated, ('task',))), [])
            for pair in ([choice, negated], [negated, choice]):
                rule = {'assert': 'bool.at_least_n', 'n': 1, 'inners': pair}
                self.assertEqual(announced((rule, ('task',))), ['coding.go'])
                self.assertEqual(announced((rule, ('task',)), (known, ())), ['coding.go'])
                self.assertEqual(announced((rule, ('task',)), ({'assert': 'const.false'}, ())), [])
        self.assertEqual(calls, [])

    async def test_any_role_announces_all(self):
        text = await self.build(ANY)
        for name in ('coding.python', 'coding.go', 'coding.python.messengers', 'testing'):
            with self.subTest(name):
                self.assertIn(name, text)

    async def test_fresh_on_every_build(self):
        await self.build(CHILDREN)
        self.put_role('coding.rust.md', role_text('coding.rust'))
        self.assertIn('coding.rust', await self.build(CHILDREN))

    async def test_resolver_registered_as_long_sync(self):
        functions = {item.name: item for item in self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)}
        self.assertEqual(functions['get_tool_description_variable_value'].function_class, FUNCTION_NON_ATOMIC)

    async def test_resolver_without_constraints_gives_all_known(self):
        await self.build(ANY)
        values = self.kernel.modules.kernel_call_module_function_non_atomic(
            MODULE, 'get_tool_description_variable_value', ('role_announces', 'other'), 'create_agent', None, None)
        self.assertIn('testing', values['role_announces'])
        self.assertNotIn('other', values, 'чужой ключ — не наш ответ')
