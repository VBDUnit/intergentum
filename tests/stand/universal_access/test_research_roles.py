# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Роли исследования (`.roles/research*.md`; ТЗ `TZ_research_roles.md`; генератор прав —
`tools/rights_trees/research.py`):
- блок `tools:` каждой роли — вывод генератора; `const.true` нет;
- **триада** (§2 ТЗ): у ролей с вебом файлы — только `research/` рабочей папки; у ролей, создающих агентов, и у
  компилятора веба нет; `fetch` — только адреса `http(s)://…` (ни путей, ни имён вложений беседы);
- конвенция ролей: узнать родителя, написать предку, создающие — и потомку, `finish_task` у всех;
- каждое ограничение загружается строго; по каждому аргументу — не меньше пяти легитимных проходят, не меньше пяти
  нелегитимных отвергаются (закрытые перечни короче — весь перечень);
- умолчание аргумента тула, который есть на стенде, проходит ограничение;
- модуль ролей собирает роли без предупреждений.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import glob
import importlib.util
import os

from kernel.lib.strict_yaml import loads
from kernel.rules import CheckContext
from tests._support.frames import as_module
from tests.base import ROOT
from tests.stand.universal_access._support import AccessStandCase

ROLES = os.path.join(ROOT, 'modules', 'universal_access', '.roles')
WEB, FILES, SPAWN = {'web_search', 'fetch'}, {'list_dir', 'read_file', 'write_file'}, {'create_agent'}


def generator():
    spec = importlib.util.spec_from_file_location('research_rights', os.path.join(ROOT, 'tools', 'rights_trees',
                                                                                  'research.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def role_files():
    return sorted(glob.glob(os.path.join(ROLES, 'research*.md')))


def header(path):
    with open(path, encoding='utf-8') as stream:
        text = stream.read()
    return text, loads(text.split('\n---', 1)[0][3:])[0]


def rights_of(head):
    return {right['tool']: right['arguments'] for right in head['tools']}


LONG = 'x' * 5000
#: (тул, аргумент) или аргумент → (легитимные, нелегитимные); `@workdir` — рабочая папка стенда.
CASES = {
    'line': (['curl https://example.org', 'curl -fsSI "https://example.org/a?b=c&d=e"'],
             ['curl --json @file https://example.org', 'curl -T a https://example.org', 'ls', 'curl https://example.org > a']),
    'commands': (['curl'], ['ls', 'curl,cat']),
    'attachments': ([], ['', 'not a chunk list']),
    'query': (['python release', 'x', 'q' * 4096, 'что такое RAG', 'site:python.org asyncio'],
              ['', 'q' * 4097, 'a\nb', 'a\x00b', 'a‮b']),
    'max_results': (['', '1', '10', '50', '07'], ['0', '51', '-1', '1.5', 'ten']),
    'provider': (['duckduckgo', 'stand', 'my-prov', 'mod: name', 'a'], ['', 'Duck', 'p' * 65, 'a/b', 'a\nb']),
    'fetch_previews': (['', 'true', 'false', 'TRUE'], ['yes', '1', 'tru', ' true', 'falsey']),
    'lang': (['', 'ru', 'en', 'de-de', 'zh-Hans'], ['r', 'ru_RU', '12', 'l' * 17, 'ru en']),
    'language': (['', 'ru', 'en', 'en-GB', 'zh-Hans-CN'], ['r', 'ru_RU', 'l' * 36, 'ru en', 'ru;q=1', 'ru\r\nX: 1']),
    'sources': (['https://python.org', 'http://a.b/c?x=1', 'https://a.org; https://b.org', 'https://x.io/' + 'a' * 100,
                 ' https://a.org '],
                ['python.org', '/etc/passwd', 'report.pdf', 'chunk_clerk_0522261432_v8p_keen_harness__U0tJTEw.md',
                 'attachment id=chunk_clerk_0522261432_v8p_keen_harness__U0tJTEw.md', 'https://a.org; /etc/x', 'file:///etc/passwd',
                 'https://a b.org', 'what is python', ';'.join(['https://a.org'] * 33), '@workdir/research/a.md']),
    'max_tokens_total': (['1', '20000', '200000', '5000', '099'], ['', '0', '200001', '1e3', '-5']),
    'max_tokens_each': (['', '1', '500', '200000', '42'], ['0', '200001', 'x', '1.0', '-1']),
    'max_bytes_each': (['', '1', '1024', '33554432', '77'], ['0', '33554433', 'x', '1.5', '-1']),
    'max_bytes_total': (['1', '1024', '33554432', '77', '100000'], ['', '0', '33554433', 'x', '-1']),
    'context': (['why', 'c' * 1992, 'the release date', 'a', 'найти дату'],
                ['', 'c' * 1993, LONG, 'c' * 1994, 'c' * 9999]),
    'multimodal': (['true', 'false', 'True'], ['yes', '', '1', 'on', 'falsey']),
    ('count_tokens', 'text'): (['a', 't' * 400000, 'hello world', 'ответ', LONG], ['', 't' * 400001, 't' * 400002,
                                                                                  't' * 500000, 't' * 400010]),
    'expression': (['5+15+20', '1', 'e' * 19920, 'sum([1, 2])', 'a = 1\na'],
                   ['', 'e' * 19921, 'e' * 20000, 'e' * 30000, 'e' * 19922]),
    'inputs': (['', 'x: 1', 'i' * 19920, 'a: 1\nb: 2', 'n: 5'], ['i' * 19921, 'i' * 20000, 'i' * 30000, 'i' * 19922,
                                                                'i' * 40000]),
    'path': (['@workdir/research/t/a.md', '@workdir/research/plan.md', '@workdir/research/t/sub/x.json',
              '@workdir/research/t/report/part-01.md', '@workdir/research/t/_synonyms.json'],
             ['@workdir/x.md', '/etc/passwd', '/mnt/attachments_in_feed_as_files/agent_fixture/a.md', '@workdir/research/../x.md', ' @workdir/research/a.md',
              '@workdir/researchx/a.md']),
    'files': (['true', 'false', 'TRUE'], ['yes', '', '1', 'on', 'falsey']),
    'folders': (['true', 'false', 'FALSE'], ['yes', '', '1', 'on', 'falsey']),
    'line_numbers': (['true', 'false', 'True'], ['yes', '', '1', 'on', 'falsey']),
    'stamp': (['true', 'false', 'True'], ['yes', '', '1', 'on', 'falsey']),
    'agents': (['true', 'false', 'True'], ['yes', '', '1', 'on', 'falsey']),
    'tools': (['true', 'false', 'True'], ['yes', '', '1', 'on', 'falsey']),
    'max_depth': (['1', '2', '16', '8', '03'], ['0', '17', '', 'x', '1.5']),
    'max_lines': (['1', '100', '1992', '42', '0999'], ['0', '1993', '', 'x', '-1']),
    'max_len': (['1', '1000', '199205', '42', '0999'], ['0', '199206', '', 'x', '-1']),
    'filter': (['*.md', '*', 'a', 'f' * 1992, 'plan*'], ['', 'a\nb', 'f' * 1993, '\x00', 'a‮b']),
    'format': (['text', 'yaml', 'TEXT'], ['json', '', 'md', 'xml', 'txt']),
    ('read_file', 'mode'): (['auto', 'text', 'attachment'], ['binary', '../text']),
    ('write_file', 'mode'): (['auto', 'text'], ['attachment', 'binary']),
    ('read_file', 'format'): (['text', 'TEXT'], ['yaml', 'json']),
    ('write_file', 'text'): (['', 'a', 'w' * 199205, '# Plan\n', 'текст'], ['w' * 199206, 'w' * 200000, 'w' * 300000,
                                                                           'w' * 199207, 'w' * 250000]),
    ('send_message', 'text'): (['hi', 's' * 19920, 'question?', 'ответ', 'a'], ['', 's' * 19921, 's' * 30000,
                                                                               's' * 19922, LONG * 5]),
    'task': (['GOAL: x', 't' * 19920, 'do it', 'задача', 'a'], ['', 't' * 19921, 't' * 30000, 't' * 19922, LONG * 5]),
    'encoding': (None, ['base64', '', 'rot13', 'zlib', 'utf-7']),
    'skill_name': (None, ['writing-skills', '', 'images', 'x', 'IMAGES-BASICS']),
    'role': (None, ['concierge', '', 'universal_access.research', 'x', 'UNIVERSAL_ACCESS.research.tiny']),
    'additional_roles': (None, ['concierge', '', 'files.operator', 'x', 'Documents.operator']),
}
#: Тулы модулей, которых этот стенд не грузит (навыки, TyphonLight, базовые тулы; инференс — заглушка): модуль ролей
#: честно предупреждает «такого тула нет» — это про стенд, а не про роль.
OFF_STAND = {'load_skill', 'calculate', 'get_context_length', 'count_tokens', 'get_alive_parent_id', 'send_message',
             'finish_task'}
#: Проверяются своими тестами модуля ролей (адресат — дерево родословной активности).
OWN_TESTS = {'target_activity_id'}


class ResearchRolesTest(AccessStandCase):
    COPIES = ('universal_access', 'files', 'download', 'search', 'roles', 'recognizer', 'forwarding', 'safe_shell', 'typhon_light')

    async def check(self, tree, value):
        with as_module('tester'):
            return await self.kernel.rules.kernel_check_assertion_tree_async(tree, value, CheckContext())

    def parse(self, text, where):
        with as_module('tester'):
            tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(text, 'yaml', name=where, strict=True)
        self.assertEqual(tuple(tree.issues), (), where)
        return tree

    def value(self, sample):
        return sample.replace('@workdir', self.workspace) if isinstance(sample, str) else sample

    async def test_shell_grants_exclude_inputs_even_for_valid_lines(self):
        for stem in ('tiny', 'large.searcher'):
            with self.subTest(role=stem), as_module('tester'):
                agent = self.agent()
                call = self.kernel.modules.kernel_call_module_function_async
                await call('roles', 'roles_set', agent, 'universal_access.research.' + stem)
                item = self.attach(agent, b'', 'sample', 'bin')
                base = dict(commands='curl', line='curl https://example.org')
                # effective_arguments omits an empty optional list with no grant. A zero-byte object still counts.
                for extra, permitted in (({}, True), ({'attachments': (item,)}, False),
                                         ({'attachments': ()}, True), ({'line': 'echo --input 1'}, False),
                                         ({'commands': 'publish_result'}, False)):
                    verdict = await call('recognizer', 'recognizer_check_tool_call_async',
                                         agent, 'run_shell_command', {**base, **extra})
                    self.assertIs(verdict['allowed'], permitted, (stem, extra, verdict))

    async def test_roles_are_the_generator_output(self):
        made = generator()
        files = role_files()
        self.assertEqual(len(files), len(made.RIGHTS))
        for stem, rights in made.RIGHTS.items():
            text, _head = header(made.role_path(stem))
            self.assertEqual(made.render(text, rights), text, f'{stem}: роль разошлась с генератором — --write')
            self.assertNotIn('const.true', text, stem)

    async def test_triad_and_convention(self):
        for path in role_files():
            _text, head = header(path)
            name, rights = head['name'], rights_of(head)
            tools = set(rights)
            with self.subTest(role=name):
                self.assertTrue({'get_alive_parent_id', 'send_message', 'finish_task'} <= tools)
                self.assertEqual('run_shell_command' in tools, name in {
                    'universal_access.research.tiny', 'universal_access.research.large.searcher'})
                if name.endswith(('.medium', '.large', '_manager')):
                    self.assertFalse(tools & WEB, 'оркестраторы и менеджеры не ходят в веб')
                if tools & SPAWN:
                    self.assertIn('activity.is_nearest_child_agent_of_caller', rights['send_message']['target_activity_id']
                                  ['constraint'])
                if name.endswith('.compiler'):
                    self.assertFalse(tools & WEB, 'компилятор не ходит в веб')
                for tool in tools & FILES:
                    tree = rights[tool]['path']['constraint']
                    self.assertIn('{{global.working_dir}}/research', tree, f'{tool}: только папка research')
                    self.assertNotIn('path.on_virtual', tree, f'{tool}: /mnt — нет')
                self.assertNotIn('open', tools, 'open (доверенное) ролям исследования не даётся')

    async def test_every_right_is_a_real_constraint(self):
        made = generator()
        problems, checked = [], 0
        seen = set()
        for stem, tool, argument, text in made.trees():
            if argument in OWN_TESTS or (tool, argument, text) in seen:
                continue
            seen.add((tool, argument, text))
            tree = self.parse(text, f'{stem}/{tool}/{argument}')
            good, bad = CASES.get((tool, argument)) or CASES.get(argument) or (None, None)
            if tool == 'run_shell_command' and argument == 'paths':
                good, bad = (['research w'], ['. rw', 'research r']) if stem.endswith('searcher') else ([''], ['. r'])
            if bad is None:
                if argument == 'answer':
                    top = int(text.split('max: ')[1].split()[0])
                    good, bad = ['a', 'x' * top, '## Status\ndone'], ['', 'x' * (top + 1), 'x' * (top + 99)]
                else:
                    problems.append(f'{tool}/{argument}: нет примеров')
                    continue
            if good is None:
                good = loads(text)[0]['values']
            for sample in good:
                if await self.check(tree, self.value(sample)) is not True:
                    problems.append(f'{stem}/{tool}/{argument}: легитимное не прошло: {str(sample)[:60]!r}')
            for sample in bad:
                if await self.check(tree, self.value(sample)) is True:
                    problems.append(f'{stem}/{tool}/{argument}: нелегитимное прошло: {str(sample)[:60]!r}')
            checked += 1
        self.assertEqual(problems, [], '\n'.join(problems))
        self.assertGreater(checked, 30)

    async def test_defaults_of_tools_on_the_stand_pass(self):
        made = generator()
        problems = []
        for stem, rights in made.RIGHTS.items():
            for tool, arguments in rights:
                with as_module('tester'):
                    found = self.kernel.tools.kernel_find_tool_atomic(tool, False)
                if not found:
                    continue                      # тула нет на стенде (инференс-заглушка, TyphonLight)
                declared = {a.name: a for a in found[0].arguments}
                for name, tree in arguments.items():
                    if name not in declared:
                        problems.append(f'{stem}/{tool}: у тула нет аргумента {name}')
                        continue
                    default = declared[name].default
                    if default is not None and await self.check(
                            self.parse(made.dump(tree), f'{tool}/{name}'), default) is not True:
                        problems.append(f'{stem}/{tool}/{name}: умолчание {default!r} не проходит')
        self.assertEqual(problems, [], '\n'.join(problems))

    async def test_roles_module_builds_them_quietly(self):
        with as_module('tester'):
            listed = await self.kernel.modules.kernel_call_module_function_async('roles', 'roles_list', False)
        names = {item[0] for item in listed}                 # (адрес, источник, путь, названия, описание)
        expected = {header(path)[1]['name'] for path in role_files()}
        self.assertLessEqual(expected, names, 'модуль ролей видит все роли исследования')
        for name in sorted(expected):
            with as_module('tester'):
                built = await self.kernel.modules.kernel_call_module_function_async('roles', 'roles_build', name)
            self.assertTrue(built, name)
        loud = [n for n in self.notifications(self.kernel, None) if n.code.startswith('roles.')
                and n.severity in ('WARNING', 'ERROR') and 'research' in repr(n.payload)
                and not (n.code == 'roles.unknown_tool_in_role' and n.payload.get('tool') in OFF_STAND)]
        self.assertEqual(loud, [], loud)
