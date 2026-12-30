# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Регистрация, неизменяемая справка, LOD и буквальные данные."""
import math

from kernel.render import TextRenderError, lod
from kernel.tools import ToolArgument, ToolChanges, ToolRegistrationError
from kernel.tools.help import MAX_DEPTH, MAX_OUTPUT, MAX_PATH
from tests.contract.kernel.tools_manager._support import ToolsContractCase, as_module, noop_body


def configure(agent):
    return None


def bank(en, ru='Описание'):
    return {'en': en, 'ru': ru}


def block(*branches):
    return '{{#lod}}' + '{{#or}}'.join(branches) + '{{/lod}}'


class HelpTest(ToolsContractCase):
    def setUp(self):
        super().setUp()
        self.k = self.make_tools_kernel()
        self.tools = self.k.tools

    def prepare(self, text, name='guide', args=(), **options):
        return self.tools.kernel_prepare_tool_description_non_atomic(name, bank(text), args, **options)

    def test_registration_shapes(self):
        for name, register in (('normal', self.register), ('room_test', self.register_tool_room),
                               ('agent_room', self.register_agent_room)):
            desc = self.prepare('Root\n# Part\nText', name)
            extra = dict(configure=configure) if name == 'agent_room' else {}
            info = register(self.k, name, description=desc, **extra)
            self.assertEqual(info.description_body('en').text, 'Root')
            self.assertEqual(info.description_body('ru').text, 'Описание')
            self.assertEqual(info.describe('en'), 'Root\n# Part\nText')
            self.assertEqual(info.description_body('ru', node=info.help.root.children['part']).text, 'Text')
        with as_module('tester'):
            simple = self.tools.kernel_register_simple_tool_atomic(
                'simple', noop_body, self.prepare('Root\n# Part', 'simple'), (), ('net',),
                external=False, default_timeout=0)
            self.assertEqual(simple.tool.help.root.children['part'].path, ('Part',))
            with self.assertRaises(ToolRegistrationError):
                self.tools.kernel_register_simple_tool_atomic(
                    'bad', noop_body, bank('Root\n## Skipped'), (), ('net',), external=True, default_timeout=0)
            self.assertFalse(self.k.acts.kernel_find_acts_atomic('act_for_tool.*', 10))

    def test_atomic_update(self):
        source = bank('Intro\n# Old\nOld text')
        desc = self.tools.kernel_prepare_tool_description_non_atomic('guide', source)
        source['en'] = 'edited'
        old = self.register(self.k, 'guide', description=desc, aliases=('lookup',))
        with as_module('tester'):
            with self.assertRaises(ToolRegistrationError):
                self.tools.kernel_update_tool_atomic('guide', ToolChanges(description=bank('# Empty')))
            self.assertIs(self.tools.kernel_find_tool_atomic('lookup', True)[0].help, old.help)
            self.assertEqual(old.description_body().text, 'Intro')
            self.tools.kernel_set_tool_enabled_atomic('guide', False)
            current = self.tools.kernel_update_tool_atomic('guide', ToolChanges(
                description=self.prepare('New\n# Renamed')))
            self.assertFalse(current.enabled)
            self.assertEqual(current.description_body().text, 'New')
            self.assertFalse(current.help.trace('Old')[1])
            with self.assertRaises(TextRenderError):
                current.description_body(node=old.help.root.children['old'])
            self.tools.kernel_delete_tool_atomic('guide')
            self.assertIsNone(self.tools.kernel_find_tool_atomic('lookup', True))

    def test_one_index_per_parent(self):
        desc = self.prepare('Start\n# A\n## File names\n## File.names\n# B\n## File names')
        for component in ('filenames', 'File_Na-mes', 'FILE\tNAMES', 'File\xa0names', 'File\u3000names'):
            nodes, ok = desc.trace(' A / ' + component)
            self.assertTrue(ok)
            self.assertEqual(nodes[-1].address, 'A/File names')
        self.assertEqual(desc.trace('B/File names')[0][-1].address, 'B/File names')
        for wrong in ('', '/A', 'A/', 'A//B', 'А', 'A/File names/Other', 'A/File..names'):
            self.assertFalse(desc.trace(wrong)[1], wrong)
        with self.assertRaisesRegex(ToolRegistrationError, 'guide.*A.*ß.*3.*SS.*4'):
            self.prepare('Root\n# A\n## ß\n## SS')
        with self.assertRaises(TypeError):
            desc.root.children['x'] = None

    def test_structure_and_bounds(self):
        for text in ('## Bad', 'Root\n## A', 'Root\n# A\n### B', 'Root\n# /', 'Root\n# _- \t',
                     'Root\n# {{name}}', 'Root\n# {a|b}', 'Root\n# File names\n# FILE-NAMES',
                     'Root\n# A\n# A', '# First', 'Root\n~~~code\n# Sample',
                     '{{#if a}}one\n# A\n{{/if}}', '{{#each xs}}one\n# A\n{{/each}}',
                     'Root {{#lod}}one\n# A\n{{#or}}x{{/lod}}', '~~~\n \n~~~', '{{summary}}',
                     'x' * (MAX_OUTPUT + 1), 'Root\n# ' + 'x' * (MAX_PATH + 1)):
            with self.subTest(text=text[:50]), self.assertRaises(ToolRegistrationError):
                self.prepare(text)
        with self.assertRaises(ToolRegistrationError):
            self.tools.kernel_prepare_tool_description_non_atomic('guide', bank('Root', 'Проза\n# Раздел'))
        self.prepare('Root\n# ' + 'a' * MAX_PATH)
        levels = ['#' * n + ' A' for n in range(1, MAX_DEPTH + 2)]
        self.prepare('Root\n' + '\n'.join(levels[:-1]))
        with self.assertRaises(ToolRegistrationError):
            self.prepare('Root\n' + '\n'.join(levels))

    def test_literal_and_fences(self):
        text = 'Root\n\\# literal\n~~~~python\n# comment\n~~~\n~~~~python\n# nested\n~~~~\n# Topic\nBody'
        desc = self.prepare(text)
        self.assertEqual(tuple(desc.root.children), ('topic',))
        text = '# Title\r\n{{name}}{{/raw}}{{#lod}}'
        arg = ToolArgument('data', description=bank(text))
        plan = self.prepare(text, args=(arg,), literal=True)
        info = self.register(self.k, 'guide', description=plan, arguments=(arg,))
        self.assertFalse(info.help.root.children)
        self.assertEqual(info.description_body().text, text)
        self.assertEqual(info.description_body(argument='data').text, text)

    def test_shared_lod_and_ties(self):
        # Равная стоимость: пустая подстановка и статический текст имеют разную длину.
        for n in (4, 5):
            for start in lod.levels([n])[1:]:
                self.assertEqual(lod.index(start, n), lod.index(math.nextafter(start, 0), n) + 1)
        self.assertEqual([(lod.index(v, 2), lod.index(v, 3)) for v in lod.levels([2, 3, 2])],
                         [(0, 0), (0, 1), (1, 1), (1, 2)])
        self.prepare('Start ' + block('', 'A'))
        with self.assertRaises(ToolRegistrationError):
            self.prepare(block('A', 'B', 'C', 'D', ''))
        with self.assertRaises(ToolRegistrationError):
            self.prepare(block('Short', block('A', '{{v}}')))
        # Одновременно оба фрагмента не могут оказаться пустыми.
        self.prepare(block('a', '{{x}}') + block('{{y}}', 'much longer prose ' * 10))
        with self.assertRaises(ToolRegistrationError):
            self.prepare(block('a', '{{x}}') + block('b', '{{y}}', 'much longer prose ' * 10))
        plan = self.prepare('Intro ' + block('a', 'b', 'c') + '\n# Extra\n' + block('1', '2', '3', '4'))
        info = self.register(self.k, 'guide', description=plan)
        self.assertEqual(info.description_body().counts, (3,))
        self.assertEqual(info.description_body(node=plan.root.children['extra']).counts, (4,))

    def test_raw_and_no_reparse(self):
        text = 'Intro {{#raw}}{{x}}{{/raw}}.\n# Part\n{{v}}'
        plan = self.prepare(text)
        info = self.register(self.k, 'guide', description=plan)
        self.assertEqual(info.description_body().data_names(1), ())
        self.assertEqual(info.description_body(node=plan.root.children['part']).data_names(1), ('v',))
