# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
from kernel.events import HandlerResult
from kernel.notifications import SEVERITY_WARNING
from kernel.snapshots import FRAME_COLLECTED, FRAME_CAPTURED, FRAME_I, FRAME_P
from tests.contract.kernel.snapshots._support import SnapshotsContractCase, frame_records


class Probe(SnapshotsContractCase):
    def test_snap05_storm(self):
        kernel = self.make_snapshot_kernel(snapshot_journal_max_bytes=4096)
        room_id, root_id = self.room(kernel)
        fast = self.context(kernel)
        idle = self.context(kernel)          # создан и не снимает
        fast.capture_frame()
        for index in range(60):
            self.add(kernel, root_id, 'x' * 512)
            fast.try_capture_p_frame()
        warnings = self.notifications(kernel, 'snapshots.journal_overflow', SEVERITY_WARNING)
        print('\nsnap-05: overflow warnings over 60 captures =', len(warnings))
        for index in range(20):
            fast.try_capture_p_frame()
        warnings2 = self.notifications(kernel, 'snapshots.journal_overflow', SEVERITY_WARNING)
        print('snap-05: after 20 idle captures without changes =', len(warnings2))

    def test_snap02_window_lost(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        context = self.context(kernel)
        context.capture_frame()
        self.add(kernel, root_id, 'окно')
        state = {'boom': True}

        def boom(payload):
            if state['boom']:
                state['boom'] = False
                raise RuntimeError('подписчик упал')
        self.subscribe(kernel, FRAME_COLLECTED, boom, module='watcher')
        try:
            context.try_capture_p_frame()
        except Exception as error:
            print('\nsnap-02: first capture raised', type(error).__name__)
        frame = context.try_capture_p_frame()
        print('snap-02: next P =', frame, 'degenerate=', frame.is_degenerate if frame else None,
              'added=', len(self.records(frame, frame_records.LABEL_MESSAGE_ADDED)) if frame and not frame.is_degenerate else 0)

    def test_snap08_known_after_censor(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        context = self.context(kernel)
        context.capture_frame()
        msg = self.add_binary(kernel, root_id, b'B' * 3000) if hasattr(self, 'add_binary') else None
        print('\nsnap-08: helper add_binary present =', msg is not None)
