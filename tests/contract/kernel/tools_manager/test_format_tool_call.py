# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Чистая печать вызова тула — `kernel_format_tool_call_non_atomic` (арх 044 §5а, канон v26.55; ТЗ
`TZ_kernel_v26_55_tool_call`): эталонный строгий YAML; нагрузка тула высшего порядка — вторым документом; секреты
не заглушаются (это забота вызывающего); дверь печати в ленту — та же функция над заглушёнными аргументами."""

from kernel.entities.activity import ToolLaunchParams
from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import ChunkId
from kernel.lib import strict_yaml
from kernel.modules.context import ModuleContext
from tests.contract.kernel.tools_manager._support import A, SECRET_PLACEHOLDER, ToolsContractCase, as_module

#: Без хвоста-идентификатора чанку нужно ядро (акты времени); готовая строка с хвостом «data» — видимое имя `data.csv`.
CHUNK_ID = 'chunk_cherry_1314223481_k9x_blue_orange__ZGF0YQ'


class FormatToolCallTest(ToolsContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_tools_kernel()
        self.tools = self.kernel.tools

    def fmt(self, *args, **kwargs):
        return self.tools.kernel_format_tool_call_non_atomic(*args, **kwargs)

    def test_reference_yaml_lane(self):
        chunk = TextChunk('x', extension='csv', identifier=ChunkId(CHUNK_ID))
        text = self.fmt('read_file', (('path', '/a'), ('note', 'l1\nl2'), ('files', (chunk,))))
        self.assertEqual(text, 'tool: read_file\npath: /a\nnote: |-\n  l1\n  l2\nfiles: data.csv')
        self.assertEqual(strict_yaml.loads(text), [{'tool': 'read_file', 'path': '/a', 'note': 'l1\nl2',
                                                     'files': 'data.csv'}])

    def test_dict_and_pairs_print_the_same(self):
        self.assertEqual(self.fmt('t', {'a': '1', 'b': 'two'}), self.fmt('t', (('a', '1'), ('b', 'two'))))
        self.assertEqual(self.fmt('noop', ()), 'tool: noop')

    def test_payload_is_the_second_document(self):
        payload = ToolLaunchParams('download', (('url', 'http://h/x'),))
        text = self.fmt('run_in_background', (), payload=payload)
        self.assertEqual(text, 'tool: run_in_background\n---\ntool: download\nurl: http://h/x')
        self.assertEqual(strict_yaml.loads(text), [{'tool': 'run_in_background'},
                                                    {'tool': 'download', 'url': 'http://h/x'}])

    def test_payload_inside_arguments_is_refused(self):
        payload = ToolLaunchParams('download', (('url', 'http://h/x'),))
        with self.assertRaises(TypeError):
            self.fmt('run_in_background', (('tool', payload),))
        with self.assertRaises(TypeError):
            self.fmt('t', (('a', 1),))
        with self.assertRaises(TypeError):
            self.fmt('t', (), payload='download')

    def test_function_does_not_mask_secrets(self):
        self.register(self.kernel, 'login', arguments=(A('user'), A('password', secret=True)))
        text = self.fmt('login', {'user': 'bob', 'password': 'pw'})
        self.assertEqual(strict_yaml.loads(text), [{'tool': 'login', 'user': 'bob', 'password': 'pw'}])

    def test_print_door_is_the_function_over_masked_arguments(self):
        self.register(self.kernel, 'login', arguments=(A('user'), A('password', secret=True)))
        _room, root = self.room(self.kernel)
        acts = self.kernel.activities
        with as_module('caller'):
            message_id = acts.kernel_add_tool_call_message_atomic(root, 'login', {'user': 'bob', 'password': 'pw'})
        printed = acts.kernel_get_message_atomic(root, message_id).chunks_non_atomic()[0].text
        self.assertEqual(printed, self.fmt('login', {'user': 'bob', 'password': SECRET_PLACEHOLDER['en']}))

    def test_modules_have_a_context_door(self):
        self.assertTrue(callable(getattr(ModuleContext, 'kernel_format_tool_call_non_atomic', None)),
                        'модулям нужна дверь контекста (потребитель — инференс)')


class PrintDoorMasksEveryLevelTest(ToolsContractCase):
    """Дверь печати в ленту заглушает секреты на каждом уровне вызова — у нагрузки тула высшего порядка и у нагрузки
    нагрузки (цепочка) — по регистрации тула этого уровня (арх 044 §5а, концепт распознавателя «Секреты нагрузки тула
    высшего порядка»); имя аргумента сравнивается без регистра, как при проверке схемы."""

    def setUp(self):
        super().setUp()
        self.kernel = self.make_tools_kernel()
        self.tools = self.kernel.tools
        self.register(self.kernel, 'login', arguments=(A('user'), A('password', secret=True)))
        self.register(self.kernel, 'run_in_background', wraps_next_call=True)
        self.register(self.kernel, 'retry', wraps_next_call=True)
        _room, self.root = self.room(self.kernel)
        self.stub = SECRET_PLACEHOLDER['en']

    def printed(self, tool_name, arguments):
        acts = self.kernel.activities
        with as_module('caller'):
            message_id = acts.kernel_add_tool_call_message_atomic(self.root, tool_name, arguments)
        return acts.kernel_get_message_atomic(self.root, message_id).chunks_non_atomic()[0].text

    def test_payload_secret_is_masked(self):
        payload = ToolLaunchParams('login', (('user', 'bob'), ('password', 'pw1992')))
        text = self.printed('run_in_background', (('tool', payload),))
        self.assertNotIn('pw1992', text)
        self.assertEqual(strict_yaml.loads(text), [{'tool': 'run_in_background'},
                                                    {'tool': 'login', 'user': 'bob', 'password': self.stub}])

    def test_chain_secret_is_masked_at_every_level(self):
        inner = ToolLaunchParams('login', (('user', 'bob'), ('password', 'pw0905')))
        outer = ToolLaunchParams('retry', (('tool', inner),))
        text = self.printed('run_in_background', (('tool', outer),))
        self.assertNotIn('pw0905', text)
        self.assertEqual(strict_yaml.loads(text)[-1], {'tool': 'login', 'user': 'bob', 'password': self.stub})

    def test_argument_name_case_does_not_reveal_a_secret(self):
        text = self.printed('login', (('user', 'bob'), ('Password', 'pw92')))
        self.assertNotIn('pw92', text)

    def test_record_masking_covers_a_chain(self):
        inner = ToolLaunchParams('login', (('user', 'bob'), ('password', 'pw0509')))
        outer = ToolLaunchParams('retry', (('tool', inner),))
        tool = self.tools.resolve_for_launch('run_in_background')
        masked = self.tools.masked_arguments(tool, (('tool', outer),))
        self.assertNotIn('pw0509', repr(masked))

    def test_first_message_masks_the_payload(self):
        payload = ToolLaunchParams('login', (('user', 'bob'), ('Password', 'pw1905')))
        tool_id = self.launch(self.kernel, self.root, 'run_in_background', (('tool', payload),))
        acts = self.kernel.activities
        first = acts.kernel_get_feed_snapshot_non_atomic(tool_id).messages[0]
        self.assertNotIn('pw1905', ''.join(chunk.text for chunk in first.chunks if isinstance(chunk, TextChunk)))
