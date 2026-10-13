# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 1.9 (snap-04): порядок записей журнала снимков о глобальных переменных равен порядку записей в
хранилище — запись в журнал делается под воротами хранилища, в той же критической секции, что и сама запись. Два
потока ОС пишут одну переменную; первому между записью и журналом «подкладывают» второго — последний `GLOBAL_SET`
кадра P равен живому значению при любом исходе гонки. Удаление и interlocked-операции — тот же путь. Писатели зовут
акты `global.var.*` напрямую (как тела актов и потоки модулей — без замка ядра): обёртки менеджера `kernel_global_*`
атомарны и серилизовали бы гонку замком ядра."""
import threading

from kernel.snapshots import FRAME_P
from sync.threads import spawn_thread
from tests._support.waiting import DEADLINE
from tests.contract.kernel.snapshots._support import SnapshotsContractCase, as_module, frame_records
from tests.contract.sync._support import deadline_sanity

NAME = 'race_1992'


def _act(kernel, name, *args):
    return kernel.acts.kernel_get_act_atomic(name).run(*args).value
#: Сколько первый писатель ждёт второго между записью и журналом: при журнале под воротами второй до конца первого
#: не пишет, и ждать его бессмысленно — ожидание ограничено, чтобы это было видно, а не висело.
HOLD = 0.5


class _Interposer:
    """Крючок журнала снимков с подножкой: запись первого писателя в журнал задерживается, пока второй не отпишется."""

    def __init__(self, original, first_at_journal, second_done):
        self._original = original
        self._first_at_journal = first_at_journal
        self._second_done = second_done
        self._armed = True

    def note_global_change(self, name, value, deleted, has_previous, previous):
        if self._armed and value == 'first':
            self._armed = False
            self._first_at_journal.set()
            self._second_done.wait(HOLD)
        return self._original.note_global_change(name, value, deleted, has_previous, previous)

    def __getattr__(self, item):
        return getattr(self._original, item)


class GlobalsJournalOrderTest(SnapshotsContractCase):
    def _globals_of(self, frame, label):
        return [(r.fields[1], r.fields[2] if label == frame_records.LABEL_GLOBAL_SET else None)
                for r in self.records(frame, label) if r.fields[1] == NAME]

    def _race(self, kernel, first, second):
        """`first` и `second` — операции над переменной из двух потоков; первый между записью и журналом ждёт второго."""
        hooks = kernel.globals._hooks
        first_at_journal, second_done = threading.Event(), threading.Event()
        original = hooks.snapshot_hooks
        hooks.snapshot_hooks = _Interposer(original, first_at_journal, second_done)
        self.addCleanup(setattr, hooks, 'snapshot_hooks', original)

        def one():
            with as_module('writer_one'):
                first()

        def two():
            self.assertTrue(first_at_journal.wait(DEADLINE))
            with as_module('writer_two'):
                second()
            second_done.set()
        threads = [spawn_thread(one, sanity=deadline_sanity(), name='writer-one'),
                   spawn_thread(two, sanity=deadline_sanity(), name='writer-two')]
        for handle in threads:
            handle.result(deadline_sanity())

    def test_the_last_global_set_in_the_frame_is_the_live_value_whatever_the_race(self):
        kernel = self.make_snapshot_kernel()
        self.room(kernel)
        context = self.context(kernel, notifications=False)
        context.capture_frame()
        self._race(kernel, lambda: _act(kernel, 'global.var.set', NAME, 'first'),
                   lambda: _act(kernel, 'global.var.set', NAME, 'second'))
        live = kernel.globals.kernel_global_get_atomic(NAME)
        frame = context.try_capture_p_frame()
        self.assertEqual(frame.kind, FRAME_P)
        sets = self._globals_of(frame, frame_records.LABEL_GLOBAL_SET)
        self.assertEqual(len(sets), 1, 'схлопывание: одна запись на переменную в окне')
        self.assertEqual(sets[0][1], live, 'последняя запись журнала — живое значение: журнал пишется под воротами')

    def test_delete_and_interlocked_follow_the_same_path(self):
        kernel = self.make_snapshot_kernel()
        self.room(kernel)
        context = self.context(kernel, notifications=False)
        kernel.globals.kernel_global_set_atomic(NAME, 'first')
        context.capture_frame()
        self._race(kernel, lambda: _act(kernel, 'global.var.set', NAME, 'first'),
                   lambda: _act(kernel, 'global.var.delete', NAME))
        self.assertFalse(kernel.globals.kernel_global_exists_atomic(NAME))
        frame = context.try_capture_p_frame()
        self.assertEqual(self._globals_of(frame, frame_records.LABEL_GLOBAL_SET), [])
        self.assertEqual(self._globals_of(frame, frame_records.LABEL_GLOBAL_DELETED), [(NAME, None)],
                         'итог окна — удаление, как в мире')
        kernel.globals.kernel_global_set_atomic(NAME, 'first')
        context.try_capture_p_frame()
        self._race(kernel, lambda: _act(kernel, 'global.var.set', NAME, 'first'),
                   lambda: _act(kernel, 'global.var.exchange', NAME, 'swapped'))
        frame = context.try_capture_p_frame()
        self.assertEqual(self._globals_of(frame, frame_records.LABEL_GLOBAL_SET), [(NAME, 'swapped')])
        self.assert_no_warnings(kernel)
