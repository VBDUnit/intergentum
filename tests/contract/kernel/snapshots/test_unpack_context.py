# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 1.1: контекст восстановления снимка — наследник контекста с ядром — рождает свежий контекст той же
конфигурации (коллекция тел, политика, перечень недостающих, мир-владелец) без записей тел."""
from kernel.serialization.structural import DanglingBodyError
from kernel.snapshots.materialize import SnapshotUnpackContext
from tests.contract.kernel.snapshots._support import SnapshotsAsyncContractCase


class SnapshotUnpackContextTest(SnapshotsAsyncContractCase):
    def test_fresh_context_shares_the_collection_and_policy_but_not_the_bodies(self):
        kernel = self.make_snapshot_kernel()
        bodies, missing, notes = {}, [], []
        template = SnapshotUnpackContext(kernel, bodies, 'corrupted', missing, notes.append, (1992, 9, 5))
        fresh = template.fresh_non_atomic()
        self.assertIs(type(fresh), SnapshotUnpackContext)
        self.assertEqual(fresh.configuration_non_atomic(), template.configuration_non_atomic())
        self.assertIs(fresh.configuration_non_atomic()['bodies'], bodies, 'коллекция тел общая')
        self.assertIs(fresh.configuration_non_atomic()['missing'], missing)
        with self.assertRaises(DanglingBodyError):
            fresh.body(1, 'probe')
