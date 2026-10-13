# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 2.1 (MM-01, MM-05б, MM-07): ячейка занятости — входы и биты закрытия в одном слове. Закрытие,
вставшее между чтением слова и входом, роняет вход; атомарное закрытие — только пустой; отмена удаления не открывает
закрытую выгрузкой; «ушёл последний из закрытой» — ровно один раз."""
from sync.busy_cell import CLOSE_ALREADY, CLOSE_BUSY, CLOSE_DONE, BusyCell
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from tests.contract.sync._support import SyncContractCase, deadline_sanity

#: Попыток входа у потока-работника: достаточно, чтобы закрытие пришлось на середину цикла.
ATTEMPTS = 19920


class BusyCellTest(SyncContractCase):
    def test_entries_and_close_outcomes(self):
        cell = BusyCell()
        self.assertTrue(cell.try_enter())
        self.assertEqual((cell.entries, cell.closed), (1, False))
        self.assertEqual(cell.try_close(), CLOSE_BUSY, 'атомарное закрытие занятой — отказ, бит не ставится')
        self.assertFalse(cell.closed)
        self.assertFalse(cell.leave(), 'ушёл последний из открытой — будить некого')
        self.assertEqual(cell.try_close(), CLOSE_DONE)
        self.assertEqual(cell.try_close(), CLOSE_ALREADY, 'уже закрытая пустая — снимать без ошибки')
        self.assertFalse(cell.try_enter())
        self.assertTrue(cell.idle_closed)
        self.assertTrue(cell.reopen())
        self.assertTrue(cell.try_enter())
        self.assertTrue(cell.close(), 'закрыть занятую безусловно можно: она была открыта')
        self.assertTrue(cell.closed and not cell.idle_closed)
        self.assertTrue(cell.leave(), 'ушёл последний из закрытой — ровно здесь будят ждущих снятия')
        self.assertTrue(cell.idle_closed)
        with self.assertRaises(RuntimeError):
            cell.leave()

    def test_close_reports_whether_it_was_open(self):
        cell = BusyCell()
        self.assertTrue(cell.close())
        self.assertFalse(cell.close(), 'второе закрытие — присоединение к первому')

    def test_cancel_of_a_deletion_does_not_reopen_a_cell_retired_by_unload(self):
        cell = BusyCell()
        self.assertTrue(cell.close())                 # удаление с ожиданием начато
        cell.retire()                                 # выгрузка владельца
        self.assertFalse(cell.reopen(), 'удаление отменено, но выгрузка закрыла — остаётся закрытой')
        self.assertTrue(cell.closed and cell.retired)
        self.assertFalse(cell.try_enter())
        self.assertEqual(cell.try_close(), CLOSE_ALREADY)

    def test_entry_in_a_layer_thread_against_closing_never_slips_through(self):
        cell = BusyCell()
        started = ManualResetEvent('busy-cell-started')
        log = {'entered': 0, 'refused': 0, 'last_leaves': 0, 'entered_after_refusal': 0}

        def worker():
            refused_seen = False
            for _ in range(ATTEMPTS):
                if cell.try_enter():
                    log['entered'] += 1
                    if refused_seen:
                        log['entered_after_refusal'] += 1
                    if cell.leave():
                        log['last_leaves'] += 1
                else:
                    log['refused'] += 1
                    refused_seen = True
                if log['entered'] == 509:
                    started.set()
        handle = spawn_thread(worker, sanity=deadline_sanity(), name='busy-cell-worker')
        started.wait(deadline_sanity())
        self.assertTrue(cell.close() or cell.closed)
        handle.result(deadline_sanity())
        self.assertGreater(log['refused'], 0)
        self.assertEqual(log['entered_after_refusal'], 0, 'после первого отказа ни один вход не проскочил')
        self.assertEqual(cell.entries, 0)
        self.assertLessEqual(log['last_leaves'], 1, '«ушёл последний из закрытой» — не больше одного раза')
        self.assertTrue(cell.idle_closed)
