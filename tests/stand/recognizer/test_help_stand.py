# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Живая справка: реальный вызов, права по паре, невидимые промежуточные главы."""
import json

from kernel.tools import ToolArgument, ToolChanges
from tests.stand.recognizer._support import TESTER, as_module
from tests.stand.recognizer.test_catalog_stand import CatalogCase, NAME_ANY

TREE = 'Basic. {{#lod}}Read all instructions.{{#or}}Read.{{/lod}}\n# Files\nPrivate prose\n## Attachments\nRead data\n' \
       '### Detail\nDeep\n## Closed\nDo not print\n# Other\n## Attachments\nSend data'
PATHS = NAME_ANY + '  section:\n    constraint: |\n      assert: str.value_in\n      values: [Files/Attachments]\n'


async def never():
    raise AssertionError('help started the target')


class GuideTest(CatalogCase):
    TABLE = dict(CatalogCase.TABLE, roles={'critical': True})

    async def asyncSetUp(self):
        await super().asyncSetUp()
        with as_module(TESTER):
            self.info = self.tools.kernel_register_tool_non_atomic(
                'guide', never, dict(en=TREE, ru='Основа'), default_timeout=0, aliases=('manual',))
        self.right(self.agent_id, 'guide')

    def views(self, names=('guide',), **options):
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_non_atomic(
                'recognizer', 'recognizer_tool_presentations', self.agent_id, names, **options)

    async def lookup(self, name='guide', **params):
        return await self.ask('describe_tool', json.dumps(dict(name=name, **params)))

    def confirmation(self):
        # Тот же договор 042, что у gui.user_confirmed. Пока ответа нет, нельзя
        # вызывать ни тело с готовым вердиктом, ни асинхронный запрос к человеку.
        calls = []

        def cached(value, ctx):
            calls.append('sync')
            return True

        async def interactive(value, ctx):
            calls.append(value)
            return True

        with as_module(TESTER):
            self.kernel.rules.kernel_register_assertion_atomic(
                'stand.request_confirmation', cached, (), False, 'тестовый запрос подтверждения',
                can_run_sync=lambda value: False, body_async=interactive,
                prose={'ru': lambda params: 'подтверждение', 'en': lambda params: 'confirm'})
        return calls

    async def test_preview_never_requests_confirmation(self):
        calls = self.confirmation()
        self.right(self.agent_id, 'describe_tool', extra=NAME_ANY +
                   '  section:\n    constraint: |\n      assert: stand.request_confirmation\n')
        self.assertNotIn('Subtopics', self.views()['guide']['description'])
        self.assertNotIn('Subtopics', await self.lookup())
        self.assertEqual(calls, [])
        self.assertIn('Read data', await self.lookup(section='Files/Attachments'))
        self.assertEqual(calls, ['Files/Attachments'])

    async def test_outline_depends_only_on_the_necessary_branches(self):
        calls = self.confirmation()
        self.right(self.agent_id, 'describe_tool', extra=NAME_ANY + """  section:
    constraint: |
      assert: bool.at_least_n
      n: 1
      inners:
        - assert: bool.not
          inner:
            assert: stand.request_confirmation
        - assert: str.value_in
          values: [Files]
""")
        for text in (self.views()['guide']['description'], await self.lookup()):
            self.assertIn('# Files', text)
            self.assertNotIn('# Other', text)
        self.assertEqual(calls, [])

    async def test_hidden_and_missing_targets_and_catalog_itself(self):
        self.right(self.agent_id, 'describe_tool')
        self.assertIn('section', await self.lookup('describe_tool'))
        with as_module(TESTER):
            self.tools.kernel_update_tool_atomic('guide', ToolChanges(visible=False))
        self.assertEqual(self.views(), {})
        for name in ('guide', 'absent'):
            self.assertIn(await self.lookup(name), self.variants('catalog.no_tool', name=name))

    async def test_weak_catalog_right_is_bounded_by_ancestor_and_denial(self):
        parent = self.agent_id
        self.register_tool('sub_agent', arguments=())
        self.agent_id = self.child(parent)
        self.right(self.agent_id, 'guide', extended=True)
        self.right(self.agent_id, 'describe_tool', extended=True)
        self.assertNotIn('Subtopics', self.views()['guide']['description'])
        self.right(parent, 'describe_tool', extra=NAME_ANY +
                   '  section:\n    constraint: |\n      assert: str.value_in\n      values: [Files]\n')
        text = self.views()['guide']['description']
        self.assertIn('# Files', text)
        self.assertNotIn('# Other', text)
        self.right(parent, 'guide', deny=True)
        self.assertEqual(self.views(), {})

    async def test_name_is_required_before_launch(self):
        self.right(self.agent_id, 'describe_tool')
        with as_module(TESTER):
            result = await self.kernel.modules.kernel_call_module_function_async(
                'recognizer', 'recognizer_check_tool_call_async', self.agent_id, 'describe_tool', {})
        self.assertFalse(result['allowed'])
        self.assertEqual(result['reason'], 'arguments')
        self.assertIn('name', result['text'])

    async def test_secret_values_are_not_descriptions(self):
        token = ToolArgument('token', description=dict(en='Access token', ru='Токен'), secret=True, optional=True)
        with as_module(TESTER):
            self.tools.kernel_register_tool_non_atomic(
                'vault', never, dict(en='Use the vault', ru='Хранилище'), arguments=(token,), default_timeout=0)
        self.right(self.agent_id, 'vault', extra='arguments:\n  token:\n    description: private_example\n'
                   '    constraint: |\n      assert: str.value_in\n      values: [private_example]\n')
        self.right(self.agent_id, 'describe_tool')
        text = await self.lookup('vault')
        self.assertIn('Access token', text)
        self.assertIn('Secret', text)
        self.assertNotIn('private_example', text)
        self.assertNotIn('private_example', str(self.views(('vault',))))
        self.assertNotIn('token', self.views(('vault',), external=True)['vault']['arguments'])

    async def test_nodes_alias_typo_and_rename(self):
        self.right(self.agent_id, 'describe_tool')
        root = await self.lookup()
        self.assertIn('# Files\n# Other', root)
        self.assertNotIn('Private prose', root)
        self.assertNotIn('Attachments', root)
        self.assertIn('Read data', await self.lookup(section='fi-les / Atta_chments'))
        self.assertIn('Send data', await self.lookup(section='Other/Attachments'))
        self.assertNotIn('Basic.', await self.lookup(section=''))
        self.assertNotIn('Subtopics', await self.lookup(section='Files/Attachments/Detail'))
        typo = await self.lookup(section='Files/Attachemnts')
        self.assertIn('## Attachments', typo)
        self.assertNotIn('Read data', typo)
        self.assertNotIn('Deep', typo)
        self.code('state').SETTINGS.detector.allow_aliases = True
        alias = await self.ask('help_tool', '{"name":"manual","section":"Files/Attachments"}')
        self.assertIn('Read data', alias)
        with as_module(TESTER):
            plan = self.tools.kernel_prepare_tool_description_non_atomic(
                'guide', dict(en='Changed\n# Files\n## Renamed\nNew', ru='Изменено'))
            self.tools.kernel_update_tool_atomic('guide', ToolChanges(description=plan))
        self.assertIn('## Renamed', await self.lookup(section='Files/Attachments'))
        self.assertIn('Changed', self.views()['guide']['description'])
        self.assertNotIn('# Other', self.views()['guide']['description'])

    async def test_direct_without_parent(self):
        self.right(self.agent_id, 'describe_tool', extra=PATHS)
        self.assertNotIn('Subtopics', await self.lookup())
        direct = await self.lookup(section='Files/Attachments')
        self.assertIn('# Files\n## Attachments\nRead data', direct)
        for text in ('Private prose', 'Closed', 'Detail', 'Subtopics'):
            self.assertNotIn(text, direct)
        self.assertNotIn('Subtopics', self.views()['guide']['description'])

    async def test_route_revoked_and_disabled(self):
        self.assertNotIn('Subtopics', self.views()['guide']['description'])
        self.right(self.agent_id, 'describe_tool')
        self.assertIn('# Files', self.views()['guide']['description'])
        self.assertNotIn('# Files', self.views(external=True)['guide']['description'])
        with as_module(TESTER):
            self.tools.kernel_set_tool_enabled_atomic('guide', False)
        self.assertIn('disabled', await self.lookup())
        self.assertEqual(self.views(), {})
        with as_module(TESTER):
            self.tools.kernel_set_tool_enabled_atomic('guide', True)
        self.right(self.agent_id, 'describe_tool', deny=True)
        self.assertNotIn('# Files', self.views()['guide']['description'])
        self.right(self.agent_id, 'guide', deny=True)
        self.assertEqual(self.views(), {})

    async def test_correlated_name_and_path(self):
        with as_module(TESTER):
            self.tools.kernel_register_tool_non_atomic('other', never, dict(en=TREE, ru='Кратко'), default_timeout=0)
        self.right(self.agent_id, 'other')
        pairs = '''  section:
    uses:
      - name
    constraint: |
      assert: bool.at_least_n
      n: 1
      inners:
'''
        for name, value in (('guide', 'Files'), ('other', 'Other')):
            pairs += f'''        - assert: bool.all
          inners:
            - assert: dict.value_asserts
              key: name
              inner:
                assert: str.value_in
                values: [{name}]
            - assert: dict.value_asserts
              key: value
              inner:
                assert: str.value_in
                values: [{value}]
'''
        self.right(self.agent_id, 'describe_tool', extra=NAME_ANY + pairs)
        views = self.views(('guide', 'other'))
        self.assertIn('# Files', views['guide']['description'])
        self.assertNotIn('# Other', views['guide']['description'])
        self.assertIn('# Other', views['other']['description'])
        self.assertNotIn('# Files', views['other']['description'])

    async def test_root_only_then_additional_right(self):
        self.right(self.agent_id, 'describe_tool', extra=NAME_ANY)
        self.assertIn('Basic.', await self.lookup())
        self.assertNotIn('Subtopics', await self.lookup())
        self.assertNotIn('section', self.views(('describe_tool',))['describe_tool']['arguments'])
        self.right(self.agent_id, 'describe_tool')
        self.assertIn('section', self.views(('describe_tool',))['describe_tool']['arguments'])
