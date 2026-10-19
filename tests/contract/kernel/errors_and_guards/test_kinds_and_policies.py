# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.16 §3 п.2–3: классы ошибок без «прочего», действия политики, умолчания 080 §4, формат `error_processing.toml`
(вердикт 5 открытия) и его проверка."""
from kernel.errors import ErrorAction, ErrorKind, ErrorPolicies, ErrorPoliciesError
from tests.contract.kernel.errors_and_guards._support import ErrorsContractCase

#: Стартовый набор 080 §3 и классы точек, найденных при реализации (записка §2).
CANON_KINDS = {'event_handler_error', 'tool_body_error', 'module_init_error', 'module_unload_error',
               'module_state_error', 'act_error', 'effector_error', 'background_task_error', 'event_recursion',
               'internal_kernel_error'}
FOUND_KINDS = {'public_function_error', 'tool_launch_check_error', 'room_configure_error'}


class KindsTest(ErrorsContractCase):
    def test_no_catch_all_kind(self):
        values = {kind.value for kind in ErrorKind}
        for forbidden in ('other', 'unknown', 'misc', 'generic', 'error', 'прочее'):
            self.assertNotIn(forbidden, values, 'класса «прочее» не существует (080 §3)')

    def test_canon_kinds_and_found_kinds_exist(self):
        self.assertEqual({kind.value for kind in ErrorKind}, CANON_KINDS | FOUND_KINDS)

    def test_actions(self):
        self.assertEqual({action.value for action in ErrorAction}, {'log', 'shutdown', 'return_error'})


#: Классы одного исполнения (вердикт архитектора 19.10 к отчёту 2.6 ч. II): сбой тела тула, проверки запуска, настройки
#: корневой, акта, эффектора, публичной функции, фоновой задачи, обработчика события — ошибка этого исполнения, не повод останова системы,
#: и у критического модуля тоже (ошибка чтения одного файла — не синий экран драйвера).
EXECUTION_KINDS = {'tool_body_error', 'tool_launch_check_error', 'room_configure_error', 'act_error', 'effector_error',
                   'public_function_error', 'background_task_error', 'event_handler_error'}


class PoliciesTest(ErrorsContractCase):
    def test_defaults_critical_shutdown_noncritical_log(self):
        policies = ErrorPolicies.from_raw({})
        for kind in ErrorKind:
            expected = ErrorAction.LOG if kind.value in EXECUTION_KINDS else ErrorAction.SHUTDOWN
            self.assertEqual(policies.action(kind, 'any', critical=True), expected, kind)
            self.assertEqual(policies.action(kind, 'any', critical=False), ErrorAction.LOG, kind)

    def test_execution_kinds_still_take_shutdown_from_the_file(self):
        policies = ErrorPolicies.from_raw({'kinds': {'tool_body_error': {'critical': 'shutdown'}}})
        self.assertEqual(policies.action('tool_body_error', 'any', critical=True), ErrorAction.SHUTDOWN)
        self.assertEqual(policies.action('tool_body_error', 'any', critical=False), ErrorAction.LOG)

    def test_kind_section_overrides_defaults(self):
        policies = ErrorPolicies.from_raw({'kinds': {'tool_body_error': {'critical': 'log', 'noncritical': 'shutdown'}}})
        self.assertEqual(policies.action(ErrorKind.TOOL_BODY_ERROR, 'm', critical=True), ErrorAction.LOG)
        self.assertEqual(policies.action(ErrorKind.TOOL_BODY_ERROR, 'm', critical=False), ErrorAction.SHUTDOWN)
        self.assertEqual(policies.action(ErrorKind.MODULE_STATE_ERROR, 'm', critical=True), ErrorAction.SHUTDOWN, 'прочие — умолчания')

    def test_half_section_keeps_the_other_default(self):
        policies = ErrorPolicies.from_raw({'kinds': {'module_state_error': {'noncritical': 'return_error'}}})
        self.assertEqual(policies.action(ErrorKind.MODULE_STATE_ERROR, 'm', critical=False), ErrorAction.RETURN_ERROR)
        self.assertEqual(policies.action(ErrorKind.MODULE_STATE_ERROR, 'm', critical=True), ErrorAction.SHUTDOWN)

    def test_module_section_overrides_kind_section_for_that_module_only(self):
        policies = ErrorPolicies.from_raw({'kinds': {'tool_body_error': {'critical': 'shutdown', 'noncritical': 'log'}},
                                           'modules': {'files': {'tool_body_error': 'shutdown'}}})
        self.assertEqual(policies.action(ErrorKind.TOOL_BODY_ERROR, 'files', critical=False), ErrorAction.SHUTDOWN)
        self.assertEqual(policies.action(ErrorKind.TOOL_BODY_ERROR, 'other', critical=False), ErrorAction.LOG)

    def test_module_names_are_case_insensitive(self):
        policies = ErrorPolicies.from_raw({'modules': {'Files': {'act_error': 'shutdown'}}})
        self.assertEqual(policies.action(ErrorKind.ACT_ERROR, 'files', critical=False), ErrorAction.SHUTDOWN)

    def test_internal_kernel_error_of_kernel_follows_the_critical_column(self):
        policies = ErrorPolicies.from_raw({'kinds': {'internal_kernel_error': {'critical': 'log'}}})
        self.assertEqual(policies.action(ErrorKind.INTERNAL_KERNEL_ERROR, 'kernel', critical=True), ErrorAction.LOG)

    def test_malformed_files_are_refused_with_the_place(self):
        cases = (
            ({'kinds': {'other': {'critical': 'log'}}}, 'other'),
            ({'kinds': {'act_error': {'critical': 'explode'}}}, 'explode'),
            ({'kinds': {'act_error': {'sometimes': 'log'}}}, 'sometimes'),
            ({'kinds': {'act_error': 'log'}}, 'act_error'),
            ({'modules': {'files': {'act_error': 'panic'}}}, 'panic'),
            ({'modules': {'files': {'nope_error': 'log'}}}, 'nope_error'),
            ({'modules': {'files': 'log'}}, 'files'),
            ({'policy': {}}, 'policy'),
        )
        for raw, needle in cases:
            with self.subTest(raw=raw):
                with self.assertRaises(ErrorPoliciesError) as caught:
                    ErrorPolicies.from_raw(raw)
                self.assertIn(needle, str(caught.exception))

    def test_embedded_kernel_runs_on_defaults(self):
        kernel = self.make_kernel()
        self.assertEqual(kernel.errors.policies.action(ErrorKind.ACT_ERROR, 'm', critical=False), ErrorAction.LOG)
        self.assertEqual(kernel.errors.policies.action(ErrorKind.ACT_ERROR, 'm', critical=True), ErrorAction.LOG,
                         'акт — класс одного исполнения')
        self.assertEqual(kernel.errors.policies.action(ErrorKind.MODULE_STATE_ERROR, 'm', critical=True), ErrorAction.SHUTDOWN)

    def test_kernel_takes_policies_from_the_host(self):
        """Хозяин (`main`) даёт политики при сборке — разобранными или как после `tomllib`; не по форме — сборка не
        начинается."""
        kernel = self.make_kernel(error_policies={'kinds': {'act_error': {'noncritical': 'shutdown'}}})
        self.assertEqual(kernel.errors.policies.action(ErrorKind.ACT_ERROR, 'm', critical=False), ErrorAction.SHUTDOWN)
        kernel.shutdown()
        with self.assertRaises(ErrorPoliciesError):
            self.make_kernel(error_policies={'kinds': {'act_error': {'noncritical': 'boom'}}})
