# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейты канона `KernelNotifications` и boot-лога (арх 040 §1.1; навык `kernel` §11; ТЗ §3 п.8; вердикт архитектора
по A-02 второго ревью): ядро получает ПУТЬ файла boot-лога; до старта менеджера актов пишет в него напрямую
(единственная тропа без актов — актов ещё нет), после старта — только актом `fs.file.append` вне замка ядра
(акт не атомарной ступени из-под `KernelLock` не зовётся — арх 041 §2), строки — в порядке рождения."""
import os

from kernel.acts import ACT_RUN_BEFORE, KIND_WRAPPED
from kernel.acts import names as act_names
from kernel.events import FORM_SYNC
from kernel.notifications import SEVERITIES, SEVERITY_WARNING
from sync.atomic import Atomic
from tests._support import world
from tests._support.frames import as_module
from tests.contract.kernel.kernel_lock_and_context._support import KernelContractCase, settings
from tests.contract.sync._support import wait_until


def _never(path, data):
    raise AssertionError('тело затенённого акта звать не должны')


def _disk_gone(path, data, *, call_body, raise_external_touched):
    raise OSError(f'запись {path} не удалась: диск отвалился (1992)')


class NotificationsTest(KernelContractCase):
    def _log_path(self):
        return os.path.join(self.tmp_dir(), 'boot.log')

    @staticmethod
    def _text(path):
        return world.read_text(path)

    def test_boot_lines_go_directly_before_acts_and_by_the_act_after(self):
        path = self._log_path()
        appends = Atomic(0)
        kernel = self.make_kernel(settings=settings(bootlog_whole_run=True), bootlog_path=path)
        text = self._text(path)
        for piece in ('создан lock', 'создан acts', '_start lock', '_start acts', 'boot complete'):
            self.assertIn(piece, text, 'вехи сборки — в файле, и до старта актов тоже')

        def count(payload):
            if payload.act == act_names.FS_FILE_APPEND_ACT_NAME:
                appends.increment()
        kernel.events.kernel_subscribe_atomic(ACT_RUN_BEFORE, count, FORM_SYNC)
        kernel.notifications.kernel_notify_atomic('INFO', 'kernel.test.hello', 'привет, мир')
        self.assertTrue(wait_until(lambda: 'привет, мир' in self._text(path)))
        self.assertGreaterEqual(appends.get(), 1, 'после старта актов строка легла в файл актом fs.file.append')
        lines = [line for line in self._text(path).splitlines() if line]
        self.assertEqual(lines[-1].split(' | ')[1:], ['kernel', 'INFO', 'kernel.test.hello', 'привет, мир'])
        self.assertEqual(lines.index(next(l for l in lines if 'boot complete' in l)) + 1, len(lines) - 1,
                         'порядок строк — порядок рождения оповещений')

    def test_boot_complete_closes_the_log_by_default(self):
        path = self._log_path()
        kernel = self.make_kernel(bootlog_path=path)
        self.assertIn('boot complete', self._text(path))
        self.assertIsNone(kernel.bootlog_path, 'после «boot complete» лог закрыт по умолчанию')
        before = self._text(path)
        kernel.notifications.kernel_notify_atomic('INFO', 'kernel.test.after', 'после закрытия')   # не падает
        self.assertEqual(self._text(path), before)

    def test_whole_run_flag_keeps_the_log_to_shutdown(self):
        path = self._log_path()
        kernel = self.make_kernel(settings=settings(bootlog_whole_run=True), bootlog_path=path)
        self.assertEqual(kernel.bootlog_path, path)
        kernel.shutdown()
        self.assertIn('shutdown', self._text(path), 'строка завершения дописана до выхода из shutdown')
        self.assertIsNone(kernel.bootlog_path)

    def test_a_failing_append_act_closes_the_log_with_one_warning_and_does_not_slow_the_kernel(self):
        """ТЗ 1.15ж, пакет 1.14 (BL-01, BL-02): акт записи упал — писарь не умирает молча: лог гаснет, одно WARNING
        `kernel.bootlog_failed`, дальнейшие оповещения и `shutdown` не ждут потолка писаря."""
        path = self._log_path()
        kernel = self.make_kernel(settings=settings(bootlog_whole_run=True), bootlog_path=path)
        with as_module('breaker'):
            kernel.acts.kernel_shadow_act_atomic(act_names.FS_FILE_APPEND_ACT_NAME, _never, kind=KIND_WRAPPED,
                                                 wrapper=_disk_gone)
        kernel.notifications.kernel_notify_atomic('INFO', 'kernel.test.doomed', 'эта строка не ляжет')
        # Доклад рождается в потоке писаря после того, как лог погашен: ждать надо доклада, а не закрытия.
        self.assertTrue(wait_until(lambda: self.notifications(kernel, 'kernel.bootlog_failed', SEVERITY_WARNING)),
                        'отказ акта доложен')
        self.assertIsNone(kernel.bootlog_path, 'лог закрыт после отказа акта')
        warnings = self.notifications(kernel, 'kernel.bootlog_failed', SEVERITY_WARNING)
        self.assertEqual(len(warnings), 1)
        self.assertIn('1992', warnings[0].payload)
        self.assertIn(f'boot-лог {path!r} погашен', warnings[0].payload, 'в докладе — путь погашенного лога, а не None')
        started = world.monotonic()
        for index in range(12):
            kernel.notifications.kernel_notify_atomic('INFO', 'kernel.test.after', f'после {index}')
        kernel.shutdown()
        self.assertLess(world.monotonic() - started, 1.0, 'ни контрольные точки, ни shutdown не ждут мёртвого писаря')
        self.assertFalse(kernel.is_alive())
        self.assertEqual(len(self.notifications(kernel, 'kernel.bootlog_failed', SEVERITY_WARNING)), 1)

    def test_without_a_path_there_is_no_log(self):
        kernel = self.make_kernel()
        self.assertIsNone(kernel.bootlog_path)
        kernel.notifications.kernel_notify_atomic('INFO', 'kernel.test.quiet', 'x')

    def test_ring_is_bounded_and_severity_validated(self):
        kernel = self.make_kernel(settings=settings(notification_ring=3))
        for index in range(5):
            kernel.notifications.kernel_notify_atomic('DEBUG', 'kernel.test.n', index)
        self.assertEqual([e.payload for e in kernel.notifications.ring_snapshot()], [2, 3, 4])
        with self.assertRaises(ValueError):
            kernel.notifications.kernel_notify_atomic('LOUD', 'kernel.test.n', 1)
        with self.assertRaises(ValueError):
            kernel.notifications.kernel_notify_atomic('INFO', 'no_dot', 1)
        self.assertEqual(SEVERITIES, ('TRACE', 'DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'))

    def test_entry_carries_source_from_action_context(self):
        from kernel.action_context import ActionFrame, frame_scope
        kernel = self.make_kernel()
        with frame_scope(ActionFrame(kind='tool_body', module='files', activity=None, room=None, entity='read_file')):
            kernel.notifications.kernel_notify_atomic('WARNING', 'files.disk_quota_exceeded', 'квота')
        self.assertEqual(kernel.notifications.ring_snapshot()[-1].source, 'files')
