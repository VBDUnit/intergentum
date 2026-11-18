# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Разовый I из рекордера с только что созданным контекстом и настоящими дочерними процессами."""
import importlib
import shutil
from pathlib import Path

from kernel.entities.activity import ToolLaunchParams
from kernel.serialization import kernel_deserialize_non_atomic
from kernel.snapshots import COHERENCE_FROZEN, records as fr
from tests.base import ROOT
from tests.stand.process_rooms._support import CHILD_DEADLINE, ProcessRoomStandCase, as_module, wait_until_async


class InstantTreeTest(ProcessRoomStandCase):
    def parent_modules(self):
        from tests.stand.bootstrap._support import BootstrapStandCase, PARENT_ROOT
        folder, settings = BootstrapStandCase.module_set(self, extra=('stand_rooms',), root=PARENT_ROOT)
        shutil.copytree(Path(ROOT) / 'modules' / 'recorder', Path(folder) / 'recorder',
                        ignore=shutil.ignore_patterns('__pycache__'))
        return folder, settings

    async def test_fresh_context_captures_nested_processes(self):
        kernel = await self.parent_kernel()
        with as_module('tester'):
            room = kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('stand_nest_named', ()),
                                                                   'process')
        self.assertTrue(await wait_until_async(lambda: kernel.globals.kernel_global_try_get_atomic('grand_root_id')[0],
                                               CHILD_DEADLINE))
        source = importlib.import_module('modules.recorder.instant_source')
        with as_module('recorder'):
            (path, name), = await source.live(self.tmp_dir())
        self.assertTrue(name.endswith('_I.frame'))
        records, _ = kernel_deserialize_non_atomic(Path(path).read_bytes())
        self.assertEqual(fr.parse_header(records[0]).coherence, (COHERENCE_FROZEN, True, ()))
        child, = [r for r in records if r.label == fr.LABEL_CHILD_FRAME]
        self.assertEqual(fr.child_frame_room(child), room.value)
        child_records, _ = kernel_deserialize_non_atomic(fr.child_frame_bytes(child))
        grandchild, = [r for r in child_records if r.label == fr.LABEL_CHILD_FRAME]
        grandchild_records, _ = kernel_deserialize_non_atomic(fr.child_frame_bytes(grandchild))
        self.assertEqual(fr.parse_header(grandchild_records[0]).coherence, (COHERENCE_FROZEN, True, ()))
