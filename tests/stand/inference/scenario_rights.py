# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Права → объявления тулов с настоящим распознавателем (ТЗ 2.5 §5; решение 22.10: разбор права — зона
распознавателя, `recognizer_parse_right`): описание тула и аргументов — готовые тексты права (их отрисовал модуль
ролей), чего в праве нет — английское описание из реестра; аргументы и их обязательность — из реестра; запрет и
право, которого машина прав не признаёт, — не объявляются; тул, которого нет, и битое право — заметкой в потоке.

Файл не называется `test_*`: его запускает отдельным интерпретатором обёртка `test_rights_stand.py` — копия пакета
распознавателя в процессе тестов одна, и стенд распознавателя её уже занял.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os

from kernel.entities.meta import AREA_GLOBAL
from tests._support.module_packages import load_modules
from tests._support import world
from tests.base import ROOT
from tests.stand.inference import _support as inference_stand
from tests.stand.inference._support import A
from tests.stand.inference.test_request_stand import _FeedBuilder

RECOGNIZER = 'recognizer'
TABLE = {'inference': {'critical': True}, RECOGNIZER: {'critical': True}}
TYPE = 'type'
RIGHT = '''tool: read_file
description: |-
  Reads a file from disk.
arguments:
  path:
    description: |-
      Where to read: a path inside /data.
    constraint: |
      assert: const.true
'''
# Дополнительные поля допустимы только при явном ограничении каждого из них.
WITH_FIELDS = RIGHT + """  files:
    constraint: |
      assert: const.true
  hidden_required:
    constraint: |
      assert: const.true
"""
_COPIED = []
#: Начало инструкции формата вызова (`[render].tools_call_format` по умолчанию).
FORMAT_MARK = 'To call a tool'


def _module_set():
    folder = inference_stand.module_set()
    if not _COPIED:
        world.copy_tree(os.path.join(ROOT, 'modules', RECOGNIZER), os.path.join(folder, RECOGNIZER),
                        ignore=world.ignore_patterns('__pycache__', 'tests'))
        _COPIED.append(folder)
    return folder


class _HelpRequests:
    async def test_current_outline_and_ready_literals(self):
        async def never(**kwargs):
            raise AssertionError('preparing a request started a tool')

        with inference_stand.as_module(inference_stand.TESTER):
            self.kernel.tools.kernel_register_tool_non_atomic(
                'read_file', never, dict(en='Original. {{summary}}\n# Files\nPrivate prose\n## Deep\nOther prose',
                                        ru='Прочитать файл'), arguments=(A('path'), A('extra', optional=True)),
                default_timeout=0)
        agent = self.quiet_agent()

        def grant(text):
            self.add(agent, text, author=self.root, meta=((AREA_GLOBAL, TYPE, 'tool'),))

        def permanent(request):
            return str(request.get('tools', ())) + request['system']

        grant(RIGHT.replace('Reads a file from disk.', 'Already rendered {{literal}}.'))
        before = permanent(await self.wake(agent))
        self.assertIn('Already rendered {{literal}}.', before)
        self.assertNotIn('Subtopics', before)
        self.assertNotIn('argument extra', before)
        grant('tool: describe_tool\narguments:\n  name:\n    constraint: |\n      assert: const.true\n'
              '  section:\n    constraint: |\n      assert: const.true\n')
        grant('tool: read_file\narguments:\n  extra:\n    constraint: |\n      assert: const.true\n')
        self.add(agent, 'again')
        await self.settle(agent, 2)
        current = permanent(self.request())
        self.assertEqual(current.count('Already rendered {{literal}}.'), 1)
        self.assertIn('# Files', current)
        self.assertIn('argument extra', current)
        for marker in ('## Deep', 'Private prose', 'Other prose', '{{summary}}'):
            self.assertNotIn(marker, current)
        grant('tool: describe_tool\ndeny: true\n')
        self.add(agent, 'final')
        await self.settle(agent, 3)
        closed = permanent(self.request())
        self.assertNotIn('# Files', closed)
        self.assertIn('Already rendered {{literal}}.', closed)


class RightsDeclarationTest(_HelpRequests, _FeedBuilder):
    def load_modules(self):
        load_modules(self.kernel, _module_set(), TABLE)

    def right(self, agent, text):
        return self.add(agent, text, author=self.root, meta=((AREA_GLOBAL, TYPE, 'tool'),))

    async def test_texts_come_from_the_right_and_the_rest_from_the_registry(self):
        self.register_tool('read_file', arguments=(A('hidden_script', optional=True), A('path'),
                                                   A('files', 'chunks', optional=True), A('hidden_required')))
        agent = self.quiet_agent()
        self.right(agent, WITH_FIELDS)
        request = await self.wake(agent)
        self.assertEqual(request['tools'], [{
            'name': 'read_file', 'description': 'Reads a file from disk.',
            'parameters': {'type': 'object', 'properties': {
                'path': {'type': 'string', 'description': 'Where to read: a path inside /data.'},
                'files': {'type': 'string', 'description': 'argument files'},
                'hidden_required': {'type': 'string', 'description': 'argument hidden_required'}},
                'required': ['path', 'hidden_required']}}])
        self.assertNotIn(FORMAT_MARK, request['system'], 'тулы полем провайдера — формат вызова задаёт шаблон модели')

    async def test_without_texts_in_the_right_the_registry_speaks(self):
        self.register_tool('read_file', arguments=(A('path'),))
        agent = self.quiet_agent()
        self.right(agent, 'tool: read_file\narguments:\n  path:\n    constraint: |\n      assert: const.true\n')
        request = await self.wake(agent)
        [item] = request['tools']
        self.assertEqual((item['description'], item['parameters']['properties']['path']['description']),
                         ('tool read_file', 'argument path'))

    async def test_a_denied_tool_is_not_declared_and_not_noted(self):
        self.register_tool('read_file', arguments=(A('path'),))
        agent = self.quiet_agent()
        self.right(agent, RIGHT)
        self.right(agent, 'tool: read_file\ndeny: true\n')
        request = await self.wake(agent)
        self.assertNotIn('tools', request)
        self.assertFalse([m for m in request['messages'] if 'read_file' in m['content']])

    async def test_a_missing_tool_and_a_broken_right_are_notes_in_the_stream(self):
        agent = self.quiet_agent()
        self.right(agent, 'tool: ghost\n')
        self.right(agent, 'tool: read_file\narguments: [broken]\n')
        request = await self.wake(agent)
        self.assertNotIn('tools', request)
        notes = [m['content'] for m in request['messages'] if m['role'] == 'user' and m['content'] != 'go']
        self.assertEqual(len(notes), 2, notes)
        self.assertIn('ghost', notes[0])
        self.assertFalse(self.notifications(self.kernel, 'inference.recognizer_unavailable'))

    async def test_declarations_are_stable_between_requests(self):
        self.register_tool('read_file', arguments=(A('path'),))
        agent = self.quiet_agent()
        self.right(agent, RIGHT)
        first = await self.wake(agent, 'one')
        self.add(agent, 'two')
        await self.settle(agent, 2)
        self.assertEqual(first['tools'], self.request()['tools'], 'кеш разбора и сборка — байт в байт')


class NativeToolsRefusedTest(_FeedBuilder):
    """ТЗ «Порядок 04.11» §5: сервер отверг запрос с полем `tools` (как llama-server без `--jinja`) — WARNING, этой
    паре «провайдер, модель» тулы текстом, тот же запрос сразу повторяется; следующий — сразу текстом."""
    EXTRA = {'reject_tools': True}

    def load_modules(self):
        load_modules(self.kernel, _module_set(), TABLE)

    async def test_a_refused_tools_field_falls_back_to_text_once_and_for_good(self):
        self.register_tool('read_file', arguments=(A('path'),))
        agent = self.quiet_agent()
        self.add(agent, RIGHT, author=self.root, meta=((AREA_GLOBAL, TYPE, 'tool'),))
        await self.wake(agent)
        self.assertEqual(len(self.requests), 2, 'отказ и сразу повтор')
        self.assertIn('tools', self.request(0))
        self.assertNotIn('tools', self.request(1))
        self.assertIn(FORMAT_MARK, self.request(1)['system'], 'тулы — текстом с инструкцией формата')
        self.assertEqual(len(self.notifications(self.kernel, 'inference.native_tools_refused')), 1)
        self.add(agent, 'more')
        await self.settle(agent, 2)
        self.assertNotIn('tools', self.request())
        self.assertEqual(len(self.notifications(self.kernel, 'inference.native_tools_refused')), 1, 'сказано раз')


class SystemTextDeclarationTest(_HelpRequests, _FeedBuilder):
    """Тулы текстом в `system` (`tools_placement = system_text`; трассы porridge, ibis, baku 03.11): кроме списка тулов
    модель получает, КАК вызывать, — инструкцию и пример эталонной печатью ядра (тот же формат, что распознаватель
    читает с полной надёжностью); без неё модель выдумывала формат на каждом прогоне (решение владельца 03.11)."""
    SETTINGS_TAIL = '\n[models."dummy-model"]\ntools_placement = "system_text"\n'

    def load_modules(self):
        load_modules(self.kernel, _module_set(), TABLE)

    async def test_the_call_format_follows_the_tools_list(self):
        self.register_tool('read_file', arguments=(A('hidden_script', optional=True), A('path'),
                                                   A('files', 'chunks', optional=True), A('hidden_required')))
        agent = self.quiet_agent()
        self.add(agent, WITH_FIELDS, author=self.root, meta=((AREA_GLOBAL, TYPE, 'tool'),))
        request = await self.wake(agent)
        self.assertNotIn('tools', request)
        system = request['system']
        self.assertIn('Available tools:', system)
        self.assertNotIn('hidden_script', system)
        self.assertIn('hidden_required', system)
        self.assertIn(FORMAT_MARK, system)
        example = self.call_text('read_file', (('path', '<value>'), ('files', '<line 1>\n<line 2>')))
        self.assertIn(example, system, 'пример — эталонной печатью ядра по первому тулу')
        self.assertLess(system.index('Available tools:'), system.index(FORMAT_MARK), 'сначала тулы, потом как звать')

    async def test_no_tools_no_format(self):
        agent = self.quiet_agent()
        request = await self.wake(agent)
        self.assertNotIn(FORMAT_MARK, request['system'])
