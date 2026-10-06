# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.12 §4 п.6–7: `{{#iif}}` — дерево утверждений в TOML внутри тега, ключ проверяемого значения, тег дерева,
затенение вердиктов; асинхронные утверждения в попытке синхронного рендера — по канону 042 (готовый ответ,
логика Клини, функция решения только при упоре в асинхронный узел); асинхронный рендер — честная проверка
(ТЗ §1 п.3, п.6–7; записка §2–§3)."""
import dataclasses

from kernel.render import DEFAULT, AsyncDecision, RenderAssertionError
from tests.contract.kernel.text_render_and_fs._support import (RenderAsyncContractCase, RenderContractCase, render,
                                                                render_async)

STARTS = '''{{#iif path
assert = "str.starts_with"
prefix = "/home"
}}внутри{{else}}снаружи{{/iif}}'''

TAGGED = '''{{#iif path
#@tag path_ok
assert = "test.counted"
}}да{{else}}нет{{/iif}}'''

ASK = '''{{#iif q
#@tag human
assert = "test.ask_human"
}}разрешено{{else}}запрещено{{/iif}}'''

ASK_OR_TRUE = '''{{#iif q
assert = "bool.at_least_n"
n = 1
[[inners]]
assert = "const.true"
[[inners]]
assert = "test.ask_human"
}}разрешено{{else}}запрещено{{/iif}}'''


class _Verdicts:
    def __init__(self):
        self.ready = {}
        self.asked = []


def _register(case, kernel, verdicts, counted):
    def can_run_sync(argument):
        return argument in verdicts.ready

    def body(argument):
        return verdicts.ready[argument]

    async def body_async(argument):
        verdicts.asked.append(argument)
        return argument == 'можно'

    def counted_body(argument):
        counted.append(argument)
        return True

    case.register(kernel, 'test.ask_human', body, sync_allowed=True, can_run_sync=can_run_sync,
                  body_async=body_async)
    case.register(kernel, 'test.counted', counted_body)


class IifSyncTest(RenderContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_render_kernel()
        self.verdicts = _Verdicts()
        self.counted = []
        _register(self, self.kernel, self.verdicts, self.counted)

    def r(self, template, data=None, options=None):
        return render(self.kernel, template, data, options)

    def test_tree_on_a_key(self):
        self.assertEqual(self.r(STARTS, {'path': '/home/u'}), 'внутри')
        self.assertEqual(self.r(STARTS, {'path': '/etc'}), 'снаружи')

    def test_without_key_the_whole_data_is_checked(self):
        template = '{{#iif\nassert = "dict.has_key"\nkey = "token"\n}}есть{{else}}нет{{/iif}}'
        self.assertEqual(self.r(template, {'token': 1}), 'есть')
        self.assertEqual(self.r(template, {'other': 1}), 'нет')

    def test_globals_in_parameters_are_the_engine_business(self):
        self.set_global(self.kernel, 'root', '/srv')
        template = '{{#iif path\nassert = "str.starts_with"\nprefix = "{{global.root}}/data"\n}}да{{else}}нет{{/iif}}'
        self.assertEqual(self.r(template, {'path': '/srv/data/x'}), 'да')      # рендер глобальные не включал
        self.assertEqual(self.r(template, {'path': '/home'}), 'нет')

    def test_braces_in_toml_strings_and_comments_do_not_close_the_tag(self):
        template = ('{{#iif s\n# комментарий со скобками }} и {{\nassert = "str.value_in"\n'
                    'values = ["a}}b", "{x}", \'}}\']\n}}да{{else}}нет{{/iif}}')
        self.assertEqual(self.r(template, {'s': 'a}}b'}), 'да')
        self.assertEqual(self.r(template, {'s': '}}'}), 'да')
        self.assertEqual(self.r(template, {'s': 'z'}), 'нет')

    def test_known_verdicts_skip_the_check(self):
        options = dataclasses.replace(DEFAULT, known_verdicts={'path_ok': False})
        self.assertEqual(self.r(TAGGED, {'path': 'x'}, options), 'нет')
        self.assertEqual(self.counted, [])
        self.assertEqual(self.r(TAGGED, {'path': 'x'}), 'да')
        self.assertEqual(self.counted, ['x'])

    def test_async_assertion_gives_up_by_default(self):
        self.assertIsNone(self.r(ASK, {'q': 'вопрос'}))

    def test_ready_answer_is_taken(self):
        self.verdicts.ready['вопрос'] = True
        self.assertEqual(self.r(ASK, {'q': 'вопрос'}), 'разрешено')

    def test_kleene_answer_does_not_ask_the_decision(self):
        asked = []

        def decide(tag, node):
            asked.append(tag)
            return AsyncDecision.GIVE_UP
        options = dataclasses.replace(DEFAULT, on_async_assertion=decide)
        self.assertEqual(self.r(ASK_OR_TRUE, {'q': 'вопрос'}, options), 'разрешено')
        self.assertEqual(asked, [])

    def test_decisions(self):
        seen = []

        def decide(tag, node):
            seen.append((tag, node.assertion.name))
            return decision
        options = dataclasses.replace(DEFAULT, on_async_assertion=decide)
        decision = AsyncDecision.TRUE
        self.assertEqual(self.r(ASK, {'q': 'вопрос'}, options), 'разрешено')
        decision = AsyncDecision.FALSE
        self.assertEqual(self.r(ASK, {'q': 'вопрос'}, options), 'запрещено')
        decision = AsyncDecision.GIVE_UP
        self.assertIsNone(self.r(ASK, {'q': 'вопрос'}, options))
        self.assertEqual(seen[0], ('human', 'test.ask_human'))
        self.assertEqual(self.verdicts.asked, [])

    def test_decision_may_raise(self):
        def decide(tag, node):
            raise LookupError('решать нечем')
        options = dataclasses.replace(DEFAULT, on_async_assertion=decide)
        with self.assertRaises(LookupError):
            self.r(ASK, {'q': 'вопрос'}, options)

    def test_check_error_is_a_render_error(self):
        template = '{{#iif\nassert = "test.no_such_assertion"\n}}x{{/iif}}'
        with self.assertRaises(RenderAssertionError):
            self.r(template)

    def test_broken_tree_text_is_a_render_error(self):
        with self.assertRaises(RenderAssertionError):
            self.r('{{#iif\nэто = не = toml\n}}x{{/iif}}')


class IifAsyncTest(RenderAsyncContractCase):
    async def test_async_render_checks_honestly_and_ignores_the_decision(self):
        kernel = self.make_render_kernel()
        verdicts = _Verdicts()
        _register(self, kernel, verdicts, [])

        def decide(tag, node):
            raise AssertionError('асинхронный рендер не зовёт функцию решения')
        options = dataclasses.replace(DEFAULT, on_async_assertion=decide)
        self.assertEqual(await render_async(kernel, ASK, {'q': 'можно'}, options), 'разрешено')
        self.assertEqual(await render_async(kernel, ASK, {'q': 'нельзя'}, options), 'запрещено')
        self.assertEqual(verdicts.asked, ['можно', 'нельзя'])
