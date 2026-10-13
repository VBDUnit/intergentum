# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейты канона сборки `Kernel` (арх 040 §1.1; навык `kernel` §3, §12; ТЗ §3 п.1, п.2, п.10)."""
import ast
import os

from kernel.kernel import Kernel, KernelAlreadyAliveError, KernelBuildPhaseError
from kernel.lock import KernelLock
from kernel.notifications import KernelNotifications
from kernel.subsystem import KernelSubsystem
from tests.base import ROOT
from tests.contract.kernel.kernel_lock_and_context._support import KernelContractCase, settings


class _Log(list):
    pass


class Probe(KernelSubsystem):
    """Подсистема-щуп: пишет порядок хуков в общий журнал."""

    journal = _Log()
    touch_in_init = False

    def __init__(self, kernel):
        super().__init__(kernel, 'probe')
        if self.touch_in_init:
            self._kernel.lock              # обращение к другой подсистеме в фазе конструкторов
        Probe.journal.append(('init', self.name))

    def _start(self):
        self._kernel.lock                  # в фазе _start — можно
        Probe.journal.append(('start', self.name))

    def _shutdown(self):
        Probe.journal.append(('shutdown', self.name))


class FailingAfterActs(KernelSubsystem):
    """Подсистема, падающая в `_start` после того, как положила строку в очередь boot-лога."""

    def __init__(self, kernel):
        super().__init__(kernel, 'failing')

    def _start(self):
        self._notify('INFO', 'failing.hello', 'строка в очереди писаря (0905)')
        raise RuntimeError('подсистема не поднялась (1992)')

    def _shutdown(self):
        pass


class ProbeB(Probe):
    def __init__(self, kernel):
        KernelSubsystem.__init__(self, kernel, 'probe-b')
        Probe.journal.append(('init', self.name))


SUBSYSTEMS = (('lock', KernelLock), ('acts', __import__('kernel.acts.manager', fromlist=['KernelExternalActsManager']).KernelExternalActsManager), ('notifications', KernelNotifications), ('probe', Probe),
              ('probe_b', ProbeB))


class SingleKernelTest(KernelContractCase):
    def test_second_alive_kernel_in_process_is_an_error(self):
        """Второй живой `Kernel` в процессе — ошибка; после `shutdown` новый разрешён."""
        first = self.make_kernel()
        with self.assertRaises(KernelAlreadyAliveError):
            Kernel(settings=settings())
        first.shutdown()
        self.assertFalse(first.is_alive())
        second = self.make_kernel()
        self.assertTrue(second.is_alive())

    def test_kernel_holds_lock_and_notifications(self):
        kernel = self.make_kernel()
        self.assertIsInstance(kernel.lock, KernelLock)
        self.assertIsInstance(kernel.notifications, KernelNotifications)
        self.assertEqual(kernel.subsystem_names()[:3], ('lock', 'acts', 'notifications'))


class TwoPhaseAssemblyTest(KernelContractCase):
    def setUp(self):
        super().setUp()
        Probe.journal.clear()
        Probe.touch_in_init = False

    def test_touching_another_subsystem_in_init_is_a_build_phase_error(self):
        """Обращение к другой подсистеме из `__init__` — ошибка фазы сборки; ядро не живёт."""
        Probe.touch_in_init = True
        with self.assertRaises(KernelBuildPhaseError) as caught:
            Kernel(settings=settings(), subsystems=SUBSYSTEMS)
        self.assertIn('probe', str(caught.exception))
        self.assertIn('lock', str(caught.exception))
        # Неудавшаяся сборка не оставляет «живого» ядра — следующее создаётся.
        self.make_kernel()

    def test_a_failed_assembly_after_acts_raises_the_original_error_and_frees_the_place(self):
        """ТЗ 1.15ж, пакет 1.14 (П-1): подсистема после `acts` упала в `_start` при непустой очереди boot-лога —
        наружу исходная ошибка (не ошибка дописывания лога остановленными актами), очередь дописана до гашения актов
        (как в `shutdown`), лог закрыт, место в процессе освобождено."""
        path = os.path.join(self.tmp_dir(), 'boot.log')
        subsystems = SUBSYSTEMS[:3] + (('failing', FailingAfterActs),)
        with self.assertRaises(RuntimeError) as caught:
            Kernel(settings=settings(), bootlog_path=path, subsystems=subsystems)
        self.assertIn('1992', str(caught.exception))
        with open(path, encoding='utf-8') as stream:
            text = stream.read()
        self.assertIn('failing.hello', text, 'очередь писаря дописана актом до гашения менеджера актов')
        self.make_kernel()

    def test_start_order_is_the_list_and_shutdown_is_reverse(self):
        """`_start` — по списку зависимостей; `_shutdown` — в обратном порядке."""
        kernel = self.make_kernel(subsystems=SUBSYSTEMS)
        self.assertEqual([e for e in Probe.journal if e[0] == 'init'], [('init', 'probe'), ('init', 'probe-b')])
        self.assertEqual([e for e in Probe.journal if e[0] == 'start'], [('start', 'probe'), ('start', 'probe-b')])
        self.assertEqual(kernel.start_order(), ('lock', 'acts', 'notifications', 'probe', 'probe_b'))
        kernel.shutdown()
        self.assertEqual([e for e in Probe.journal if e[0] == 'shutdown'], [('shutdown', 'probe-b'), ('shutdown', 'probe')])
        self.assertEqual(kernel.shutdown_order(), ('probe_b', 'probe', 'notifications', 'acts', 'lock'))

    def test_subsystem_base_gives_name_notify_and_snapshot(self):
        kernel = self.make_kernel(subsystems=SUBSYSTEMS)
        probe = kernel.subsystem('probe')
        self.assertEqual(probe.name, 'probe')
        self.assertEqual(probe.debug_snapshot()['name'], 'probe')
        probe._notify('INFO', 'probe.hello', 'привет')
        entries = kernel.notifications.ring_snapshot()
        self.assertEqual(entries[-1].code, 'probe.hello')
        self.assertEqual(entries[-1].source, 'probe')


class EmbeddingInvariantsTest(KernelContractCase):
    def test_kernel_never_owns_the_loop_or_signals(self):
        """Инварианты встраивания (070 §8; навык `kernel` §12): ни `asyncio.run`/`run_forever`, ни сигналов в `kernel/`."""
        forbidden_calls = ('asyncio.run', 'run_forever', 'run_until_complete', 'signal.signal', 'sys.excepthook')
        offences = []
        for dirpath, _, files in os.walk(os.path.join(ROOT, 'kernel')):
            for name in files:
                if not name.endswith('.py'):
                    continue
                path = os.path.join(dirpath, name)
                with open(path, 'rb') as handle:
                    tree = ast.parse(handle.read(), filename=path)
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import) and any(a.name == 'signal' for a in node.names):
                        offences.append(f'{name}: import signal')
                    if isinstance(node, ast.Attribute):
                        text = ast.unparse(node)
                        if any(text.endswith(f) or text == f for f in forbidden_calls):
                            offences.append(f'{name}:{node.lineno}: {text}')
        self.assertEqual(offences, [])
