# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 6.16 (вердикт 2.10, старые-09): «ядро под чужим кадром» — участок ядерного кода от собственного
имени открывается только по перечислимому списку мест; незнакомое место — ошибка, а не тихий участок."""
import unittest

from kernel.action_context import (FRAME_MODULE_FUNCTION, KERNEL_IDENTITY, KERNEL_SCOPE_SITES, ActionFrame,
                                   acting_as_kernel_scope, current_identity, frame_scope)


class KernelScopeSitesTest(unittest.TestCase):
    def test_listed_site_acts_as_the_kernel(self):
        self.assertEqual(KERNEL_SCOPE_SITES, frozenset(('rooms.remote_body', 'tools.restore_execution',
                                                        'globals.apply_mirrored', 'serialization.restore_meta',
                                                        'serialization.pack_meta', 'serialization.chunk_identity',
                                                        'snapshots.materialize_meta', 'snapshots.materialize_extension',
                                                        'multimodal.result_values',
                                                        'multimodal.adopt_result')))
        with frame_scope(ActionFrame(kind=FRAME_MODULE_FUNCTION, module='visitor')):
            with acting_as_kernel_scope('rooms.remote_body'):
                self.assertEqual(current_identity(), KERNEL_IDENTITY)
            self.assertEqual(current_identity(), 'visitor', 'на выходе — прежний стек')

    def test_unlisted_site_is_refused(self):
        for site in ('modules.anything', '', None):
            with self.subTest(site=site), self.assertRaises(ValueError):
                with acting_as_kernel_scope(site):
                    pass
