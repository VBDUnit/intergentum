# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.9 §3 п.1: гейты регистрации утверждений (арх 042 §3; навык `assertions` §8; записка §7).

Прозы обязательны; имя по конвенции (неймспейс, позитивная форма); коллизия — отказ; тело с `re`/`eval`/`exec`
— отказ всем, пока автор не снимет защиту флагом регистрации (вердикт к отчёту 1.9, вопрос 5); схема
ложится на сигнатуру тела; удаляет только владелец; выгрузка модуля снимает все его утверждения.
"""
import re

from kernel.rules import AssertionRegistrationError, AssertionSchema
from tests.contract.kernel.rules_engine._support import P, RulesContractCase, as_module, phrase


def _body_ok(argument):
    return argument == 'ok'


def _body_with_re(argument, pattern):
    return re.fullmatch(pattern, argument) is not None


def _body_with_eval(argument):
    return eval(argument) is True                         # noqa: S307 — именно это гейт обязан поймать


def _body_with_exec(argument):
    namespace = {}
    exec(argument, namespace)                             # noqa: S102 — именно это гейт обязан поймать
    return namespace.get('ok') is True


def _body_hidden_re(argument):
    def inner(value):
        return re.search('x', value)
    return inner(argument) is None


_CODE_CASES = (('mod.with_re', _body_with_re, (P('pattern', 'str'),)), ('mod.with_eval', _body_with_eval, ()),
               ('mod.with_exec', _body_with_exec, ()), ('mod.hidden_re', _body_hidden_re, ()))


class RegistrationGatesTest(RulesContractCase):
    def test_prose_with_ru_and_en_is_mandatory(self):
        """Концепт 042 «Обязательный метод прозы» (правка 2026-09-27): одна проза с языком строкой; обязательны как
        минимум ru и en."""
        kernel = self.make_rules_kernel()
        rules = kernel.rules
        bad = (None, phrase('без языков'), {}, {'ru': phrase('только ru')}, {'en': phrase('only en')},
               {'ru': phrase('ру'), 'en': 'не вызываемое'}, {'ru': phrase('ру'), 'en': phrase('en'), 7: phrase('?')})
        with as_module('mod'):
            for index, prose in enumerate(bad):
                with self.subTest(prose=prose):
                    with self.assertRaises(AssertionRegistrationError) as caught:
                        rules.kernel_register_assertion_atomic(f'mod.a{index}', _body_ok, (), True, 'x', prose=prose)
                    self.assertIn('prose', str(caught.exception))
                    self.assertFalse(rules.kernel_assertion_exists_atomic(f'mod.a{index}'))
            assertion = rules.kernel_register_assertion_atomic(
                'mod.three', _body_ok, (), True, 'x',
                prose={'ru': phrase('три'), 'en': phrase('three'), 'de': phrase('drei')})
        self.assertEqual(sorted(assertion.languages), ['de', 'en', 'ru'])

    def test_missing_prose_language_falls_back_to_english_with_a_warning(self):
        kernel = self.make_rules_kernel()
        self.register(kernel, 'mod.is_ok', _body_ok, module='mod',
                      prose={'ru': phrase('равно ok'), 'en': phrase('equals ok')})
        tree = self.parse(kernel, {'assert': 'mod.is_ok'})
        self.assertEqual(tree.prose(), 'equals ok')                  # по умолчанию — английский
        self.assertEqual(tree.prose('ru'), 'равно ok')
        self.assertEqual(tree.prose('fr'), 'equals ok')
        self.assertEqual(tree.prose('fr'), 'equals ok')
        warnings = self.notifications(kernel, 'rules.prose_language_missing')
        self.assertEqual(len(warnings), 1)                           # раз на пару «утверждение — язык»
        self.assertIn('fr', str(warnings[0].payload))

    def test_registered_assertion_is_visible_with_its_passport(self):
        kernel = self.make_rules_kernel()
        assertion = self.register(kernel, 'Mod.Is_Ok', _body_ok, module='mod', sync_allowed=False,
                                  description='аргумент равен ok')
        self.assertEqual(assertion.name, 'mod.is_ok')                 # casefold
        self.assertEqual(assertion.owner, 'mod')
        self.assertFalse(assertion.sync_allowed)
        self.assertEqual(assertion.description, 'аргумент равен ok')
        self.assertTrue(kernel.rules.kernel_assertion_exists_atomic('MOD.IS_OK'))
        self.assertIn(assertion, kernel.rules.kernel_get_assertions_atomic())

    def test_name_must_follow_the_convention(self):
        kernel = self.make_rules_kernel()
        for bad in ('noname', 'mod.', '.x', 'mod.9lives', 'mod.with space', 'мод.имя', 'mod.not_empty',
                    'mod.is_not_empty', 'mod.empty_not', 42):
            with self.subTest(name=bad):
                with self.assertRaises(AssertionRegistrationError):
                    self.register(kernel, bad, _body_ok, module='mod')

    def test_collision_is_refused(self):
        kernel = self.make_rules_kernel()
        self.register(kernel, 'mod.is_ok', _body_ok, module='mod')
        with self.assertRaises(AssertionRegistrationError) as caught:
            self.register(kernel, 'MOD.is_ok', _body_ok, module='other')
        self.assertIn('занято', str(caught.exception))
        with self.assertRaises(AssertionRegistrationError):
            self.register(kernel, 'str.starts_with', _body_ok, module='mod')     # встроенное — тоже занято

    def test_regex_eval_exec_are_refused_without_the_author_waiver(self):
        kernel = self.make_rules_kernel()
        for name, body, schema in _CODE_CASES:
            with self.subTest(body=name):
                with self.assertRaises(AssertionRegistrationError) as caught:
                    self.register(kernel, name, body, schema, module='typhon_light')   # имя модуля ничего не даёт
                self.assertIn('disable_code_protection_because_author_guarantees_safety', str(caught.exception))
                with self.assertRaises(AssertionRegistrationError):
                    self.register(kernel, name, body, schema)               # ядру — тоже нельзя

    def test_author_waiver_disables_the_code_protection_and_is_reported(self):
        """Вердикт к отчёту 1.9, вопрос 5: модуль снимает защиту для своего утверждения флагом регистрации; ядро имён
        модулей не знает; снятие фиксируется оповещением."""
        kernel = self.make_rules_kernel()
        for name, body, schema in _CODE_CASES:
            with self.subTest(waived=name):
                self.register(kernel, name, body, schema, module='any_interpreter',
                              disable_code_protection_because_author_guarantees_safety=True)
                self.assertTrue(kernel.rules.kernel_assertion_exists_atomic(name))
        waived = [n for n in self.notifications(kernel, 'rules.code_protection_disabled')]
        self.assertEqual(len(waived), len(_CODE_CASES))
        self.assertIn('any_interpreter', str(waived[0].payload))

    def test_waiver_flag_must_be_boolean(self):
        kernel = self.make_rules_kernel()
        with self.assertRaises(AssertionRegistrationError):
            self.register(kernel, 'mod.is_ok', _body_ok, module='mod',
                          disable_code_protection_because_author_guarantees_safety='yes')

    def test_regex_in_prose_is_refused_too(self):
        kernel = self.make_rules_kernel()
        with self.assertRaises(AssertionRegistrationError):
            self.register(kernel, 'mod.sly', _body_ok, module='mod',
                          prose={'ru': lambda params: re.sub('a', 'b', 'текст'), 'en': phrase('sly')})

    def test_body_must_be_a_function(self):
        kernel = self.make_rules_kernel()
        for body in (None, 'str', 42, len):
            with self.subTest(body=body):
                with self.assertRaises(AssertionRegistrationError):
                    self.register(kernel, 'mod.bad', body, module='mod')

    def test_schema_must_fit_the_body_signature(self):
        kernel = self.make_rules_kernel()

        def body(argument, low, high):
            return low <= argument <= high
        with self.assertRaises(AssertionRegistrationError):
            self.register(kernel, 'mod.range_typo', body, (P('low', 'number'), P('hihg', 'number')), module='mod')
        with self.assertRaises(AssertionRegistrationError):
            self.register(kernel, 'mod.range_dup', body, (P('low', 'number'), P('low', 'number')), module='mod')
        with self.assertRaises(AssertionRegistrationError):
            self.register(kernel, 'mod.range_kind', body, (P('low', 'weird'), P('high', 'number')), module='mod')
        with self.assertRaises(AssertionRegistrationError):
            self.register(kernel, 'mod.range_default', body,
                          (P('low', 'int', default='zero'), P('high', 'number')), module='mod')
        self.register(kernel, 'mod.range', body, (P('low', 'number'), P('high', 'number')), module='mod')

    def test_variadic_only_last(self):
        kernel = self.make_rules_kernel()

        def body(argument, inners, n):
            yield from ()
            return True
        with self.assertRaises(AssertionRegistrationError):
            self.register(kernel, 'mod.bad_variadic', body, (P('inners', 'assertions'), P('n', 'int')), module='mod')

    def test_schema_object_is_accepted_as_well_as_a_tuple(self):
        kernel = self.make_rules_kernel()

        def body(argument, low):
            return argument >= low
        assertion = self.register(kernel, 'mod.at_least', body, AssertionSchema((P('low', 'number'),)), module='mod')
        self.assertEqual(tuple(p.name for p in assertion.schema.parameters), ('low',))

    def test_async_view_needs_both_hooks(self):
        kernel = self.make_rules_kernel()

        def can_run_sync(argument):
            return False

        async def body_async(argument):
            return True
        with self.assertRaises(AssertionRegistrationError):
            self.register(kernel, 'mod.half_async', _body_ok, module='mod', can_run_sync=can_run_sync)
        with self.assertRaises(AssertionRegistrationError):
            self.register(kernel, 'mod.half_async2', _body_ok, module='mod', body_async=body_async)
        with self.assertRaises(AssertionRegistrationError):
            self.register(kernel, 'mod.sync_body_async', _body_ok, module='mod', can_run_sync=can_run_sync,
                          body_async=_body_ok)
        assertion = self.register(kernel, 'mod.full_async', _body_ok, module='mod', can_run_sync=can_run_sync,
                                  body_async=body_async)
        self.assertEqual(assertion.kind, 'async')


class OwnershipTest(RulesContractCase):
    def test_only_the_owner_deletes(self):
        kernel = self.make_rules_kernel()
        self.register(kernel, 'mod.is_ok', _body_ok, module='mod')
        with as_module('other'):
            with self.assertRaises(AssertionRegistrationError) as caught:
                kernel.rules.kernel_delete_assertion_atomic('mod.is_ok')
        self.assertIn('mod', str(caught.exception))
        with as_module('mod'):
            kernel.rules.kernel_delete_assertion_atomic('MOD.is_ok')
        self.assertFalse(kernel.rules.kernel_assertion_exists_atomic('mod.is_ok'))

    def test_kernel_builtins_are_not_deletable_by_modules(self):
        kernel = self.make_rules_kernel()
        with as_module('mod'):
            with self.assertRaises(AssertionRegistrationError):
                kernel.rules.kernel_delete_assertion_atomic('str.contains')
        self.assertTrue(kernel.rules.kernel_assertion_exists_atomic('str.contains'))

    def test_unloading_a_module_removes_all_its_assertions(self):
        kernel = self.make_rules_kernel()
        self.register(kernel, 'mod.one', _body_ok, module='mod')
        self.register(kernel, 'mod.two', _body_ok, module='mod')
        self.register(kernel, 'other.one', _body_ok, module='other')
        self.assertEqual(kernel.rules.kernel_delete_all_assertions_of_atomic('mod'), 2)
        self.assertFalse(kernel.rules.kernel_assertion_exists_atomic('mod.one'))
        self.assertFalse(kernel.rules.kernel_assertion_exists_atomic('mod.two'))
        self.assertTrue(kernel.rules.kernel_assertion_exists_atomic('other.one'))

    def test_tree_with_a_deleted_type_gets_a_stub_on_the_next_load(self):
        kernel = self.make_rules_kernel()
        self.register(kernel, 'mod.is_ok', _body_ok, module='mod')
        loaded_before = self.parse(kernel, {'assert': 'mod.is_ok'})
        kernel.rules.kernel_delete_all_assertions_of_atomic('mod')
        self.assertIs(loaded_before.check('ok'), True)                # собранное дерево держит неизменяемый тип
        loaded_after = self.parse(kernel, {'assert': 'mod.is_ok'})
        self.assertEqual([issue.stage for issue in loaded_after.issues], ['name'])

    def test_registration_events_are_emitted(self):
        kernel = self.make_rules_kernel()
        seen = []
        self.subscribe(kernel, 'after_kernel_register_assertion_atomic', seen.append)
        self.register(kernel, 'mod.is_ok', _body_ok, module='mod')
        self.assertEqual([(p.assertion, p.owner) for p in seen], [('mod.is_ok', 'mod')])
