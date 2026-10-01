# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`sync.settings.debug_mode()` — единственный источник режима отладки слоя (ревизия 1.1–1.10, этап 2):
межпроцессный мьютекс и файловый мьютекс диапазона читают режим оттуда, а не своей копией."""
import os
import tempfile

from sync import settings
from sync.interprocess import InterprocessMutex
from sync.os_world import os_world
from sync.shared_memory import FileRangeMutex, LockFile
from tests.contract.sync._support import QUANTUM, SyncContractCase, deadline_sanity


class DebugModeTest(SyncContractCase):
    def _set(self, mode):
        settings.configure(settings.SyncSettings(debug=mode, quantum=QUANTUM, heavy_quantum=QUANTUM))

    def test_debug_mode_follows_configure(self):
        self._set(settings.DEBUG_MINIMAL)
        self.assertEqual(settings.debug_mode(), settings.DEBUG_MINIMAL)
        self._set(settings.DEBUG_VERBOSE)
        self.assertEqual(settings.debug_mode(), settings.DEBUG_VERBOSE)
        self.assertIs(settings.debug_mode(), settings.current().debug)

    def _history_appears_only_in_verbose(self, make):
        self._set(settings.DEBUG_MINIMAL)
        primitive = make('minimal')
        primitive.acquire(deadline_sanity(), QUANTUM)
        primitive.release()
        self.assertNotIn('history', primitive.debug_snapshot())
        self._set(settings.DEBUG_VERBOSE)
        primitive = make('verbose')
        primitive.acquire(deadline_sanity(), QUANTUM)
        primitive.release()
        self.assertEqual(len(primitive.debug_snapshot()['history']), 1)

    def test_interprocess_mutex_takes_mode_from_settings(self):
        self._history_appears_only_in_verbose(lambda tag: InterprocessMutex(name=f'ip-{tag}', world=os_world()))

    def test_file_range_mutex_takes_mode_from_settings(self):
        path = os.path.join(tempfile.mkdtemp(prefix='fmaos-debug-mode-'), 'ranges.locks')
        lock_file = LockFile.open(path, create=True)
        self.addCleanup(lock_file.unlink)
        self._history_appears_only_in_verbose(lambda tag: FileRangeMutex(lock_file, 1, name=f'range-{tag}'))

    def test_no_private_copies_of_the_mode_reader_in_the_layer(self):
        import sync.interprocess
        import sync.shared_memory
        import sync.debug
        for module in (sync.interprocess, sync.shared_memory, sync.debug):
            self.assertFalse(hasattr(module, '_debug_mode'), module.__name__)
        self.assertFalse(hasattr(sync.debug, 'debug_mode'), 'единственный debug_mode — в sync.settings')
