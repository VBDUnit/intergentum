# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.16 §3 п.1, границы актов и эффекторов (вердикты 2 и 3 открытия): вызывающий получает исключение всегда;
поломка кода тела — доклад `act_error` / `effector_error` с владельцем, у акта ядра — `internal_kernel_error`;
ответ внешнего мира (`OSError`, таймауты) и отказ границы — штатный исход, без доклада."""
from kernel.acts import SYNC
from kernel.errors import ErrorKind
from kernel.multimodal import EXECUTION_IN_PROCESS_ONLY, Analyzer
from tests.contract.kernel.errors_and_guards._support import ErrorsAsyncContractCase, ErrorsContractCase, as_module
from tests.contract.kernel.multimodal_manager import samples


def broken_act_body():
    """Поломка кода тела акта."""
    return {}['нет такого ключа']


def missing_file_act_body():
    """Ответ внешнего мира: файла нет — штатный исход акта, не «сломано»."""
    raise FileNotFoundError(2, 'нет такого файла', '/nowhere/1992-09-05.txt')


def timed_out_act_body():
    raise TimeoutError('сеть не ответила за срок')


def refused_act_body():
    """Намеренный отказ тела ядра: аргумент не по форме."""
    from kernel.acts.errors import ActRefusedValueError
    raise ActRefusedValueError('аргумент не по форме: 0x7c8')


def echo_act_body(value):
    return value


class ActBoundaryTest(ErrorsContractCase):
    def register_act(self, kernel, name, body, module='acty', arguments=()):
        with as_module(module):
            return kernel.acts.kernel_register_act_atomic(name, body, ('local',), arguments, SYNC, 'тестовый акт')

    def test_code_breakage_is_act_error_of_the_owner_and_the_caller_gets_it(self):
        for strict in (False, True):
            with self.subTest(strict=strict):
                kernel = self.make_errors_kernel(strict=strict)
                act = self.register_act(kernel, 'acty.broken.read', broken_act_body)
                with as_module('caller'), self.assertRaises(KeyError) as caught:
                    act.run()
                report = self.one_report(ErrorKind.ACT_ERROR)
                self.assertEqual(report.culprit, 'acty', 'виновник — владелец акта, не вызывающий')
                self.assertIn('acty.broken.read', report.where)
                self.assertTrue(any('act_error' in note for note in caught.exception.__notes__))
                kernel.shutdown()

    def test_outside_world_answers_are_not_reported(self):
        kernel = self.make_errors_kernel(strict=True)
        missing = self.register_act(kernel, 'acty.missing.read', missing_file_act_body)
        late = self.register_act(kernel, 'acty.late.read', timed_out_act_body)
        with as_module('caller'):
            with self.assertRaises(FileNotFoundError):
                missing.run()
            with self.assertRaises(TimeoutError):
                late.run()
        self.assertEqual(self.reports, [], 'ответ внешнего мира — штатный исход (вердикт 2)')

    def test_boundary_refusal_is_the_callers_error_not_reported(self):
        from kernel.acts import ActArgument
        kernel = self.make_errors_kernel(strict=True)
        act = self.register_act(kernel, 'acty.echo.read', echo_act_body,
                                arguments=(ActArgument('value', description='значение'),))
        with as_module('caller'), self.assertRaises(Exception):
            act.run(object())                                  # тип вне замкнутого набора границы акта
        self.assertEqual(self.reports, [])

    def test_module_act_refusal_is_the_callers_answer_not_reported(self):
        """Вердикт (б) к вопросу 2 отчёта 1.16: намеренный отказ акта модуля по смыслу аргументов — тот же
        `ActRefusedError`, что у актов ядра; вызывающему — исключение (с прежним типом наследника), доклада нет."""
        from kernel.acts.errors import ActRefusedError
        for strict in (False, True):
            with self.subTest(strict=strict):
                kernel = self.make_errors_kernel(strict=strict)
                act = self.register_act(kernel, 'acty.refuse.read', refused_act_body)
                with as_module('caller'), self.assertRaises(ValueError) as caught:
                    act.run()
                self.assertIsInstance(caught.exception, ActRefusedError)
                self.assertEqual(self.reports_of(ErrorKind.ACT_ERROR), [], 'отказ по делу — не поломка акта модуля')
                kernel.shutdown()

    def test_kernel_act_refusal_and_world_answer_are_silent_and_breakage_is_internal(self):
        """Вердикт к вопросу 1 отчёта 1.16 — (б): у тел актов ядра намеренный отказ — `ActRefusedError` (и его
        наследники с прежними типами), ответ мира — `OSError`, собственные классы ошибок ядра — тоже отказы; всё прочее
        — поломка ядра, доклад `internal_kernel_error` с виновником `kernel`."""
        from kernel.acts.errors import ActRefusedError, ActRefusedValueError
        kernel = self.make_errors_kernel(strict=True, error_policies={'kinds': {
            'internal_kernel_error': {'critical': 'log'}}})
        self.assertTrue(issubclass(ActRefusedValueError, ValueError) and issubclass(ActRefusedValueError,
                                                                                     ActRefusedError))
        refused = kernel.acts.kernel_register_act_atomic('kernel_test.refused.read', refused_act_body, ('local',), (),
                                                         SYNC, 'отказ ядра')
        missing = kernel.acts.kernel_register_act_atomic('kernel_test.missing.read', missing_file_act_body, ('local',),
                                                         (), SYNC, 'ответ мира')
        broken = kernel.acts.kernel_register_act_atomic('kernel_test.broken.read', broken_act_body, ('local',), (),
                                                        SYNC, 'поломка ядра')
        with as_module('caller'):
            with self.assertRaises(ValueError):
                refused.run()
            with self.assertRaises(FileNotFoundError):
                missing.run()
            self.assertEqual(self.reports, [])
            with self.assertRaises(KeyError):
                broken.run()
        report = self.one_report(ErrorKind.INTERNAL_KERNEL_ERROR)
        self.assertEqual((report.culprit, report.critical), ('kernel', True))
        self.assertIn('kernel_test.broken.read', report.where)

    def test_kernel_act_breakage_is_internal_kernel_error(self):
        """Встроенный акт ядра: файла нет — штатно; поломка его тела — внутренняя ошибка ядра (критическая всегда)."""
        kernel = self.make_errors_kernel(strict=True, error_policies={'kinds': {
            'internal_kernel_error': {'critical': 'log'}}})
        with as_module('caller'), self.assertRaises(OSError):
            kernel.acts.kernel_get_act_atomic('fs.file.read').run('/nowhere/0x7c8-09-05.bin')
        self.assertEqual(self.reports, [])


class EffectorBoundaryTest(ErrorsAsyncContractCase):
    async def test_effector_breakage_is_effector_error_of_the_owner(self):
        kernel = self.make_errors_kernel(strict=True)
        with as_module('content'):
            failing = kernel.multimodal.kernel_register_effector_atomic(Analyzer(
                name='analyzer_test_failing', session=samples.Failing, input_types=('text/plain',),
                execution=EXECUTION_IN_PROCESS_ONLY, max_duration=9.05))
        from kernel.entities.chunks import TextChunk
        with as_module('caller'), self.assertRaises(ValueError):
            await failing.invoke_async(TextChunk('x', type_hint='text/plain'))
        report = self.one_report(ErrorKind.EFFECTOR_ERROR)
        self.assertEqual(report.culprit, 'content')
        self.assertIn('analyzer_test_failing', report.where)
