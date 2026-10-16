# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 6.13 (вердикт 2.8б, старые-06): сырые двери меты — запись владельцев «как в записи» мимо правила
владения — только под кадром ядра. Модуль, позвавший их сам, получает `MetaAccessError`; ядро (пустой стек, атомарная
операция, вливание снимка, задача ядра) — работает; обычная запись модуля в непривязанную мету — как прежде."""
from kernel.action_context import (FRAME_ATOMIC_OPERATION, FRAME_SNAPSHOT_LOAD, FRAME_TASK, ActionFrame, frame_scope)
from kernel.entities.meta import DOOR_DETACHED, AREA_SEMILOCAL, OP_SET, Meta, MetaAccessError, MetaMutation
from tests.contract.kernel.data_units._support import UnitsContractCase, as_module

FORGED = ((AREA_SEMILOCAL, 'flag', 'victim', 1992),)


class MetaRawDoorsTest(UnitsContractCase):
    def test_module_cannot_call_raw_doors(self):
        self.make_units_kernel()
        meta = Meta(DOOR_DETACHED)
        with as_module('intruder'):
            with self.assertRaises(MetaAccessError):
                meta.restore_pairs_raw(FORGED)
            with self.assertRaises(MetaAccessError):
                meta.apply_raw(MetaMutation(OP_SET, AREA_SEMILOCAL, 'flag', 'victim', value=905))
            with frame_scope(ActionFrame(kind=FRAME_TASK, entity='own_task')), self.assertRaises(MetaAccessError):
                meta.restore_pairs_raw(FORGED)          # задача модуля — не задача ядра
        self.assertEqual(meta.all_pairs_raw(), ())

    def test_kernel_frames_pass(self):
        self.make_units_kernel()
        meta = Meta(DOOR_DETACHED)
        meta.restore_pairs_raw(FORGED)                 # само ядро: пустой стек
        for kind in (FRAME_ATOMIC_OPERATION, FRAME_SNAPSHOT_LOAD):
            with as_module('caller'), frame_scope(ActionFrame(kind=kind, entity='kernel.op')):
                meta.apply_raw(MetaMutation(OP_SET, AREA_SEMILOCAL, 'flag', 'victim', value=905))
        with frame_scope(ActionFrame(kind=FRAME_TASK, entity='kernel.task')):
            meta.restore_pairs_raw(FORGED)
        self.assertEqual(len(meta.all_pairs_raw()), 1)

    def test_module_writes_through_the_ownership_rule_as_before(self):
        self.make_units_kernel()
        meta = Meta(DOOR_DETACHED)
        with as_module('owner'):
            meta.set(AREA_SEMILOCAL, 'flag', 9)
        self.assertEqual([(key.owner, value) for key, value in meta.all_pairs_raw()], [('owner', 9)])
