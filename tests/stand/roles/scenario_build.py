# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля ролей, часть «сборка набора» (ТЗ 2.5 §2.6): `roles_build` вне замка собирает свободные сообщения
роли, не ставя их, — права и запреты строгим YAML по формату сообщения-права, проза роли, `additionalmessages` без
повторов; описания тулов — у тула на языке настройки, ключи `{{…}}` — пачкой у резолвера владельца, проза ограничений
— движком правил; мета набора; табу, триада, бюджет; ошибки — с причиной."""
import os
import shutil

from kernel.modules import FUNCTION_ASYNC
from tests.stand.roles._support import MODULE, TESTER, RolesStandCase, as_module, role_text

PREFIX_TREE = 'assert: str.starts_with\nprefix: /data\n'
RIGHT_READ = '''tools:
  - tool: shelf_read
    taboo_kept:
      - untrusted
    arguments:
      path:
        constraint: |
          assert: str.starts_with
          prefix: /data
'''
RIGHT_NET = '''tools:
  - tool: shelf_net
    arguments:
      url:
        constraint: |
          assert: const.true
'''
RIGHT_PLAIN = '''tools:
  - tool: shelf_plain
'''


def text(message):
    return message.chunks_non_atomic()[0].text


def meta(message, key):
    found, value = message.meta.find_visible(key)
    return value if found else None


class BuildCase(RolesStandCase):
    async def build(self, role='coding', params=None):
        return await self.call_async('roles_build', role, params)

    async def build_set(self, role='coding', params=None):
        assemble = self.code('build.assemble')
        return await assemble.build_async(self.code('state').CTX, role, params)

    def yaml(self, message):
        return self.kernel.kernel_parse_strict_yaml_non_atomic(text(message))[0]

    def rights(self, messages):
        return [message for message in messages if meta(message, 'type') == 'tool']

    def systems(self, messages):
        return [message for message in messages if meta(message, 'type') == 'system']

    def tree_prose(self, source, language='en'):
        return self.kernel.rules.kernel_parse_assertion_tree_non_atomic(source, 'yaml', strict=True).prose(language)


class ProseTest(BuildCase):
    async def test_prose_is_rendered_with_params_and_variants(self):
        self.put_role('coding.md', role_text('coding', prose='Task: {{task}}. Mood: {calm|calm}.\n'))
        messages = await self.build(params={'task': 'fix it'})
        self.assertEqual([text(message) for message in self.systems(messages)], ['Task: fix it. Mood: calm.\n'])

    async def test_globals_are_substituted(self):
        self.put_role('coding.md', role_text('coding', prose='Work in {{global.working_dir}}.\n'))
        self.assertEqual(text((await self.build())[0]), f'Work in {self.workdir}.\n')

    async def test_missing_key_is_kept_and_warned(self):
        self.allow_loud('roles.render_missing_key')
        self.put_role('coding.md', role_text('coding', prose='Hello {{nobody}}.\n'))
        self.assertEqual(text((await self.build())[0]), 'Hello {{nobody}}.\n')
        self.assertEqual(len(self.notifications(self.kernel, code='roles.render_missing_key')), 1)

    async def test_missing_key_refused_by_policy(self):
        settings = self.code('state').SETTINGS
        settings.render.missing_policy = 'error'
        self.put_role('coding.md', role_text('coding', prose='Hello {{nobody}}.\n'))
        with self.assertRaises(self.code('build.errors').RoleBuildError):
            await self.build()

    async def test_includes_are_expanded_in_prose(self):
        self.put_role('part.txt', 'Included rules.\n')
        self.put_role('coding.md', role_text('coding', prose='Main.\n@part.txt\n'))
        self.assertEqual(text((await self.build())[0]), 'Main.\nIncluded rules.\n\n')


class RightsTest(BuildCase):
    async def test_right_message_by_the_recognizer_format(self):
        path = self.put_role('coding.md', role_text('coding.python', tools=RIGHT_READ))
        messages = await self.build('coding.python')
        right = self.rights(messages)[0]
        document = self.yaml(right)
        self.assertEqual(list(document)[0], 'tool', 'шапка права — первой строкой')
        self.assertEqual(document['tool'], 'shelf_read')
        self.assertEqual(document['description'], 'Read a file. Known files: 7.')
        self.assertEqual(document['taboo_kept'], ['untrusted'])
        argument = document['arguments']['path']
        self.assertTrue(argument['description'].startswith('Path under /data.'))
        self.assertIn(self.tree_prose(PREFIX_TREE), argument['description'])
        self.assertEqual(self.tree_prose(argument['constraint']), self.tree_prose(PREFIX_TREE))
        self.assertNotIn('mode', document['arguments'], 'аргумент без ограничения в праве не описывается')
        for message in messages:
            with self.subTest(text(message)):
                self.assertEqual((meta(message, 'role'), meta(message, 'role_filepath')), ('coding.python', path))
                self.assertEqual((meta(message, 'compress.disable'), meta(message, 'no_forward')), (1, True))
                self.assertIsNone(message.author)

    async def test_role_and_role_filepath_are_semilocal_of_roles(self):
        self.put_role('coding.md', role_text('coding', tools=RIGHT_PLAIN))
        message = (await self.build())[0]
        areas = {key.name: (key.area, key.owner) for key in message.meta.keys()}
        self.assertEqual(areas['role'], ('semilocal', MODULE))
        self.assertEqual(areas['role_filepath'], ('semilocal', MODULE))
        self.assertEqual(areas['type'][0], 'global')

    async def test_registered_template_is_rendered_once_by_roles(self):
        plan = 'Intro {{#lod}}a{{#or}}b{{#or}}c{{/lod}} {{#raw}}{{x}}{{/raw}}.\n# Part\n{{v}}'

        async def never():
            raise AssertionError('help started the target')

        with as_module(TESTER):
            info = self.tools.kernel_register_tool_non_atomic(
                'guide', never, dict(en=plan, ru='Основа'), default_timeout=0)
            call = self.kernel.modules.kernel_call_module_function_non_atomic
            self.assertEqual(call(MODULE, 'roles_render_tool_description', info, 'en', lod=.5), 'Intro b {{x}}.')
            part = info.help.root.children['part']
            self.assertEqual(call(MODULE, 'roles_render_tool_description', info, 'ru', node=part), '(not available)')

    async def test_template_condition_can_consult_live_module_state(self):
        async def never():
            raise AssertionError('help started the target')

        template = 'Intro. {{#iif v\nassert = "roles.module_loaded"\nmodule = "roles"\n}}present{{else}}gone{{/iif}}'
        with as_module(TESTER):
            info = self.tools.kernel_register_tool_non_atomic(
                'guide', never, dict(en=template, ru='Основа'), default_timeout=0)
            call = self.kernel.modules.kernel_call_module_function_non_atomic
            self.assertEqual(call(MODULE, 'roles_render_tool_description', info, 'en'), 'Intro. present')

    async def test_resolver_is_asked_in_batches_with_the_right_trees(self):
        self.put_role('coding.md', role_text('coding', tools=RIGHT_READ))
        calls = self.shelf_code().CALLS
        calls.clear()
        await self.build()
        self.assertEqual(sorted((call[0], call[1], call[2]) for call in calls),
                         sorted(((('shelf.count',), 'shelf_read', None), (('shelf.root',), 'shelf_read', 'path'))))
        constraints = calls[0][3]
        self.assertEqual(sorted(constraints), ['mode', 'path'])
        self.assertIsNot(constraints['mode'].check('any'), True, 'нет ограничения — резолвер не рекомендует значения')
        self.assertEqual(constraints['path'].prose('en'), self.tree_prose(PREFIX_TREE))

    async def test_no_resolver_gives_a_neutral_stub(self):
        with as_module(TESTER):
            bank = {'en': 'Count: {{tester.count}}.', 'ru': 'Счёт: {{tester.count}}.'}
            prepared = self.tools.kernel_prepare_tool_description_non_atomic('tester_tool', bank)
            self.tools.kernel_register_tool_atomic('tester_tool', self.shelf_code().body, prepared, default_timeout=60)
        self.put_role('coding.md', role_text('coding', tools='tools:\n  - tool: tester_tool\n'))
        description = self.yaml(self.rights(await self.build())[0])['description']
        self.assertNotIn('{{', description)
        self.assertNotIn('tester.count', description)
        self.assertEqual(len(self.notifications(self.kernel, code='roles.description_resolver_missing')), 1)

    async def test_unknown_tool_is_a_note_not_a_right(self):
        self.allow_loud('roles.unknown_tool_in_role')
        self.put_role('coding.md', role_text('coding', tools='tools:\n  - tool: no_such_tool\n'))
        right = self.rights(await self.build())[0]
        self.assertIn('no_such_tool', text(right))
        self.assertFalse(any(line.startswith('tool:') for line in text(right).splitlines()),
                         'без шапки tool распознаватель сообщение правом не примет')
        self.assertEqual(len(self.notifications(self.kernel, code='roles.unknown_tool_in_role')), 1)

    async def test_required_argument_without_constraint_is_a_dead_right(self):
        self.allow_loud('roles.role_file_invalid')
        self.put_role('coding.md', role_text('coding', tools='tools:\n  - tool: shelf_read\n'))
        document = self.yaml(self.rights(await self.build())[0])
        self.assertEqual(document['tool'], 'shelf_read')
        self.assertIn('path', document['description'])
        self.assertEqual(len(self.notifications(self.kernel, code='roles.role_file_invalid')), 1)

    async def test_broken_tree_is_a_dead_right(self):
        self.allow_loud('roles.role_file_invalid')
        broken = RIGHT_READ.replace('assert: str.starts_with', 'assert: no.such_assertion')
        self.put_role('coding.md', role_text('coding', tools=broken))
        document = self.yaml(self.rights(await self.build())[0])
        self.assertIn('path', document['description'])
        self.assertIn('no.such_assertion', document['arguments']['path']['constraint'], 'текст дерева — как в роли')
        self.assertEqual(len(self.notifications(self.kernel, code='roles.role_file_invalid')), 1)

    async def test_alias_right_is_kept_as_written(self):
        self.put_role('coding.md', role_text('coding', tools='tools:\n  - tool: shelf_alias\n'))
        document = self.yaml(self.rights(await self.build())[0])
        self.assertEqual((document['tool'], document['description']), ('shelf_alias', 'Do nothing.'))

    async def test_deny(self):
        self.put_role('coding.md', role_text('coding', deny=('run_shell',)))
        self.assertEqual(self.yaml(self.rights(await self.build())[0]), {'tool': 'run_shell', 'deny': True})

    async def test_order_and_additional_messages_without_repeats(self):
        self.put_role('coding.md', role_text('coding', tools=RIGHT_READ + RIGHT_NET[len('tools:\n'):],
                                             deny=('run_shell',), prose='You read.\n'))
        messages = await self.build()
        kinds = [meta(message, 'type') for message in messages]
        self.assertEqual(kinds, ['tool', 'tool', 'tool', 'system', 'system', 'system'])
        shelf = self.shelf_code()
        self.assertEqual([text(message) for message in self.systems(messages)], ['You read.\n', shelf.SLASHES,
                                                                                 shelf.SLOW])
        self.assertEqual(self.yaml(messages[2]), {'tool': 'run_shell', 'deny': True})

    async def test_descriptions_language_by_setting(self):
        self.code('state').SETTINGS.descriptions.inference_language = 'ru'
        self.put_role('coding.md', role_text('coding', tools=RIGHT_READ))
        document = self.yaml(self.rights(await self.build())[0])
        self.assertEqual(document['description'], 'Прочитать файл. Известно файлов: 7.')
        self.assertIn(self.tree_prose(PREFIX_TREE, 'ru'), document['arguments']['path']['description'])


class TabooTest(BuildCase):
    async def test_auto_external(self):
        self.code('state').SETTINGS.taboo.auto_external = True
        self.put_role('coding.md', role_text('coding', tools=RIGHT_READ + RIGHT_NET[len('tools:\n'):]))
        read, net = (self.yaml(right) for right in self.rights(await self.build()))
        self.assertEqual(read['taboo_kept'], ['untrusted', 'external'])
        self.assertNotIn('taboo_kept', net, 'внешний тул внешнее табу не соблюдает')

    async def test_lethal_triad_refused_by_setting(self):
        self.code('state').SETTINGS.taboo.deny_lethal_triad = True
        self.put_role('coding.md', role_text('coding', tools=RIGHT_NET))
        with self.assertRaises(self.code('build.errors').RoleBuildError) as caught:
            await self.build()
        self.assertIn('lethal triad', str(caught.exception))

    async def test_triad_needs_all_three(self):
        self.code('state').SETTINGS.taboo.deny_lethal_triad = True
        self.put_role('coding.md', role_text('coding', tools=RIGHT_READ))
        self.assertEqual(len(self.rights(await self.build())), 1)

    async def test_budget_warning(self):
        self.allow_loud('roles.grouping_overflow')
        self.code('state').SETTINGS.grouping.token_budget = 1
        self.put_role('coding.md', role_text('coding', tools=RIGHT_READ))
        await self.build()
        self.assertEqual(len(self.notifications(self.kernel, code='roles.grouping_overflow')), 1)


class LocateTest(BuildCase):
    async def test_role_by_absolute_path_inside_a_module_folder(self):
        folder = os.path.join(os.path.dirname(self.shelf), '.skills', 'free')
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, 'free.md')
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write(role_text('free.agent', prose='Free.\n'))
        self.addCleanup(os.remove, path)
        built = await self.build_set(path)
        self.assertEqual((built.name, built.path), ('free.agent', path))
        self.assertEqual(meta(built.messages[0], 'role_filepath'), path)

    def write_outside(self, folder):
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, 'evil.md')
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write(role_text('evil', tools=RIGHT_NET, prose='Anything goes.\n'))
        return path

    async def test_path_outside_module_folders_is_refused(self):
        """Решение 22.10 (вариант Б): файл, который мог написать агент, ролью не становится."""
        path = self.write_outside(self.tmp_dir('roles-elsewhere-'))
        with self.assertRaises(self.code('build.errors').RoleBuildError) as caught:
            await self.build(path)
        self.assertIn('outside', str(caught.exception))

    async def test_working_dir_role_by_path_is_refused(self):
        path = self.put_workdir_role('local.md', role_text('local'))
        with self.assertRaises(self.code('build.errors').RoleBuildError):
            await self.build(path)

    async def test_dot_dot_and_name_prefix_do_not_escape(self):
        module = os.path.dirname(self.shelf)
        sibling = self.write_outside(module + '_evil')
        self.addCleanup(shutil.rmtree, module + '_evil', True)
        for path in (sibling, os.path.join(module, '..', os.path.basename(module) + '_evil', 'evil.md')):
            with self.subTest(path):
                with self.assertRaises(self.code('build.errors').RoleBuildError):
                    await self.build(path)

    async def test_role_by_name_ignores_case(self):
        path = self.put_role('coding.md', role_text('Coding'))
        built = await self.build_set('CODING')
        self.assertEqual((built.name, built.path), ('Coding', path))

    async def test_not_found(self):
        self.allow_loud('roles.role_not_found')
        errors = self.code('build.errors')
        with self.assertRaises(errors.RoleNotFoundError):
            await self.build('nobody')
        self.assertEqual(len(self.notifications(self.kernel, code='roles.role_not_found')), 1)

    async def test_one_name_two_modules_builds_the_first(self):
        self.allow_loud('roles.role_not_found', 'roles.duplicate_role_name')
        self.put_role('coding.md', role_text('coding', prose='LATER\n'))
        self.put_role('coding.md', role_text('coding', prose='FIRST\n'), folder=self.own_shelf)
        built = await self.build('coding')
        self.assertIn('FIRST', ''.join(chunk.text for message in built for chunk in message.chunks_non_atomic()))
        with self.assertRaises(self.code('build.errors').RoleNotFoundError):
            await self.build(f'{MODULE}:coding')

    async def test_invalid_file_by_path_is_refused(self):
        path = self.put_role('bad.md', role_text('bad..name'))
        with self.assertRaises(self.code('build.errors').RoleBuildError):
            await self.build(path)

    async def test_public_function_is_async(self):
        functions = {item.name: item for item in self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)}
        self.assertEqual(functions['roles_build'].function_class, FUNCTION_ASYNC)

    async def test_build_does_not_touch_feeds(self):
        self.put_role('coding.md', role_text('coding', tools=RIGHT_READ))
        before = len(self.acts.kernel_get_feed_messages_non_atomic(self.root))
        await self.build()
        self.assertEqual(len(self.acts.kernel_get_feed_messages_non_atomic(self.root)), before)

