# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Граница затенённого акта (концепт 041 «Затенение актов»; ТЗ 1.16 §3 п.1): исключение, вылетевшее из оригинала,
судится по владельцу оригинала — намеренный отказ ядра проходит без доклада, поломка кода ядра — доклад
`internal_kernel_error` на ядро; затенитель отвечает только за свой слой (`act_error`)."""
from kernel.acts import KIND_WRAPPED, SYNC
from kernel.errors import ErrorKind
from tests.contract.kernel.errors_and_guards._support import ErrorsContractCase, as_module


def kernel_body(value):
    return value


def kernel_wrapper_refuses(value, *, call_body, raise_external_touched):
    """Намеренный отказ обёртки ядра собственным классом ядра (как отказы менеджера блоков)."""
    from kernel.acts.errors import TalonError
    raise TalonError('талон не ваш: 0x5f3')


def kernel_wrapper_broken(value, *, call_body, raise_external_touched):
    """Поломка кода обёртки ядра."""
    return {}['нет такого ключа']


def shadow_passes(value, *, original):
    return original(value)


def shadow_broken(value, *, original):
    """Поломка кода самого затенителя — его ответственность."""
    return [][value]


class ShadowBoundaryTest(ErrorsContractCase):
    def kernel_act(self, kernel, name, wrapper):
        return kernel.acts.kernel_register_act_atomic(name, kernel_body, ('local',), (), SYNC, 'акт ядра',
                                                      kind=KIND_WRAPPED, wrapper=wrapper)

    def test_kernel_refusal_inside_the_original_is_not_the_shadowers_breakage(self):
        for strict in (False, True):
            with self.subTest(strict=strict):
                kernel = self.make_errors_kernel(strict=strict)
                act = self.kernel_act(kernel, 'kernely.refuse.read', kernel_wrapper_refuses)
                with as_module('shady'):
                    kernel.acts.kernel_shadow_act_atomic('kernely.refuse.read', shadow_passes)
                with as_module('caller'), self.assertRaises(KeyError):
                    act.run(1)
                self.assertEqual(self.reports, [], 'намеренный отказ ядра — честный ответ, не поломка затенителя')
                kernel.shutdown()

    def test_kernel_breakage_inside_the_original_is_reported_on_the_kernel(self):
        kernel = self.make_errors_kernel(strict=False)
        act = self.kernel_act(kernel, 'kernely.broken.read', kernel_wrapper_broken)
        with as_module('shady'):
            kernel.acts.kernel_shadow_act_atomic('kernely.broken.read', shadow_passes)
        with as_module('caller'), self.assertRaises(KeyError):
            act.run(1)
        report = self.one_report(ErrorKind.INTERNAL_KERNEL_ERROR)
        self.assertEqual(report.culprit, 'kernel')
        self.assertEqual(self.reports_of(ErrorKind.ACT_ERROR), [], 'затенитель за код ядра не отвечает')
        kernel.shutdown()

    def test_breakage_of_the_shadow_layer_is_the_shadowers_act_error(self):
        kernel = self.make_errors_kernel(strict=False)
        act = self.kernel_act(kernel, 'kernely.plain.read', kernel_wrapper_refuses)
        with as_module('shady'):
            kernel.acts.kernel_shadow_act_atomic('kernely.plain.read', shadow_broken)
        with as_module('caller'), self.assertRaises(IndexError):
            act.run(3)
        self.assertEqual(self.one_report(ErrorKind.ACT_ERROR).culprit, 'shady')
        kernel.shutdown()
