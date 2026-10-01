# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Разрешение полулокального ключа без держателя (ревизия 1.1–1.10, этап 3, F-14): чтение и запись дают
одно хранимое имя — поведение фиксируется до снятия мёртвой ветки."""
from kernel.entities.meta import AREA_SEMILOCAL, Meta
from tests.base import FmaosTestCase


class MetaResolveTest(FmaosTestCase):
    def test_semilocal_without_holder_resolves_the_same_for_read_and_write(self):
        meta = Meta()
        read = meta._resolve(AREA_SEMILOCAL, 'state', 'files', for_write=False)
        write = meta._resolve(AREA_SEMILOCAL, 'state', 'files', for_write=True)
        self.assertEqual(read, write)
        self.assertEqual(read, '*files/state')
