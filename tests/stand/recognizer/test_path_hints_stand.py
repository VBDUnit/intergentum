# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Подсказки о загрузке файлов проверяются через настоящий разбор вызова в ленте."""
from tests.stand.recognizer._support import A, MODULE, TESTER, RecognizerStandCase, as_module

PATH_RULE = 'arguments:\n  path:\n    constraint: |\n      assert: str.starts_with\n      prefix: ./allowed/\n'
MODE_RULE = '  mode:\n    constraint: |\n      assert: str.value_in\n      values: [attachment]\n'


class PathHintsTest(RecognizerStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.code('state').SETTINGS.attachments.allow_paths_instead_of_chunks = False
        self.caller = self.agent()
        self.register_tool('show', arguments=(A('files', 'chunks'),))
        self.register_tool('read_binary_file')
        self.register_tool('read_file', arguments=(A('path'), A('mode', optional=True)))
        self.right(self.caller, 'show')

    def check_hint(self, path, tool='show'):
        self.say(self.caller, f'tool: {tool}\nfiles: {path}')
        messages = self.feed(self.caller)
        self.assertFalse(any(self.meta_of(m).get('recognizer.path_read') for m in messages))
        self.assertTrue(self.meta_of(messages[-1]).get('recognizer.refused'))
        return self.text_of(messages[-1])

    def warm(self, tool, args):
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_non_atomic(
                MODULE, 'recognizer_check_tool_call', self.caller, tool, args)

    def test_exact_path_selects_permitted_reader(self):
        self.right(self.caller, 'read_binary_file', extra=PATH_RULE)
        self.right(self.caller, 'read_file', extra=PATH_RULE.replace('./allowed/', './other/') + MODE_RULE)
        self.warm('read_binary_file', {'path': './allowed/doc'})
        self.warm('read_file', {'path': './other/doc', 'mode': 'attachment'})
        binary = self.check_hint('./allowed/doc')
        self.assertIn('with read_binary_file', binary)
        self.assertIn('returned attachment ID', binary)
        text_reader = self.check_hint('./other/doc')
        self.assertIn('with read_file(mode=attachment)', text_reader)
        self.assertNotIn('read_binary_file', text_reader)
        refusal = self.check_hint('./outside/doc')
        self.assertIn('ask the task author', refusal)
        self.assertNotIn('read_', refusal)

    def test_cold_right_produces_a_conditional_hint(self):
        self.right(self.caller, 'read_file', extra=PATH_RULE + MODE_RULE)
        reply = self.check_hint('./unverified/doc')
        self.assertIn('If your rights allow', reply)
        self.assertIn('read_file(mode=attachment)', reply)
        self.assertNotIn('read_binary_file', reply)

    def test_no_reading_or_no_mode_constraint(self):
        self.assertIn('ask the task author', self.check_hint('./some/doc'))
        self.right(self.caller, 'read_file', extra=PATH_RULE)
        self.assertNotIn('read_file', self.check_hint('./allowed/doc'))

    def test_permitted_text_mode_does_not_authorize_attachment_mode(self):
        self.right(self.caller, 'read_file', extra=PATH_RULE + MODE_RULE.replace('[attachment]', '[text]'))
        self.warm('read_file', {'path': './allowed/doc', 'mode': 'text'})
        self.assertNotIn('read_file', self.check_hint('./allowed/doc'))

    def test_permission_requires_future_call_context(self):
        from kernel.rules.errors import AssertionContextError

        def requires_call(argument, ctx):
            if ctx.call_id is None:
                raise AssertionContextError('requires a call activity')
            return True

        with as_module(TESTER):
            self.kernel.rules.kernel_register_assertion_atomic(
                'stand.requires_call', requires_call, (), True, 'требует активность вызова',
                prose={'ru': lambda params: 'требует вызов', 'en': lambda params: 'requires a call'})
        self.right(self.caller, 'read_binary_file', extra=(
            'arguments:\n  path:\n    constraint: |\n      assert: stand.requires_call\n'))
        self.warm('read_binary_file', {'path': './a'})
        self.assertIn('If your rights allow', self.check_hint('./a'))

    def test_secret_argument_and_forbidden_target_argument(self):
        self.register_tool('secret_input', arguments=(A('files', 'chunks', secret=True),))
        self.right(self.caller, 'secret_input')
        self.right(self.caller, 'read_binary_file')
        private = self.check_hint('./hidden-file-name', tool='secret_input')
        self.assertNotIn('hidden-file-name', private)
        self.assertNotIn('read_binary_file', private)
        self.register_tool('no_files', arguments=(A('files', 'chunks'),))
        self.right(self.caller, 'no_files', extra='arguments: {}')
        refused = self.check_hint('./doc', tool='no_files')
        self.assertIn('no right sets a constraint', refused)
        self.assertNotIn('read_binary_file', refused)


class FileAssertionHintTest(RecognizerStandCase):
    def load_modules(self):
        from tests._support.module_packages import load_modules
        from tests.stand.recognizer._support import paths_module_set

        folder, self.workspace = paths_module_set()
        load_modules(self.kernel, folder, {name: {'critical': True} for name in ('recognizer', 'files', 'forwarding')})

    def test_file_dependent_permission_never_probes_the_disk(self):
        from unittest.mock import patch
        from kernel.acts.act import ExternalAct

        self.code('state').SETTINGS.attachments.allow_paths_instead_of_chunks = False
        caller = self.agent()
        self.register_tool('show', arguments=(A('files', 'chunks'),))
        self.right(caller, 'show')
        rule = f'arguments:\n  path:\n    constraint: |\n      assert: path.inside\n      dir: {self.workspace}\n'
        right_id = self.right(caller, 'read_binary_file', extra=rule)
        with as_module(TESTER):
            right = self.acts.kernel_get_message_atomic(caller, right_id)
            parsed = self.kernel.modules.kernel_call_module_function_non_atomic(MODULE, 'recognizer_parse_right', right)
            self.assertIn('path', parsed['constraints'])

        # Обычный или асинхронный файловый акт прошёл бы через одну и ту же проверку скоупа.
        touched = []
        check_scope = ExternalAct._check_scope

        def observe(act):
            if act.name.startswith('fs.'):
                touched.append(act.name)
            return check_scope(act)

        with patch.object(ExternalAct, '_check_scope', observe):
            self.say(caller, 'tool: show\nfiles: ./unverified.png')
        self.assertEqual(touched, [])
        answer = self.feed(caller)[-1]
        self.assertTrue(self.meta_of(answer).get('recognizer.refused'))
        self.assertIn('If your rights allow', self.text_of(answer))
        self.assertIn('read_binary_file', self.text_of(answer))
