# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
from kernel.entities.chunks import BinaryChunk
from kernel.events import HandlerResult
from kernel.serialization.structural import LABEL_BODY
from kernel.snapshots import BODIES_EMBED, FRAME_CAPTURED
from kernel.snapshots.records import BODY_PAYLOAD_BYTES
from tests.contract.kernel.snapshots.test_bodies import _BodiesMixin
from tests.contract.kernel.snapshots._support import SnapshotsContractCase, frame_records


class Probe08(_BodiesMixin, SnapshotsContractCase):
    def test_censored_body_marked_known(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        context = self.context(kernel, bodies=BODIES_EMBED)
        context.capture_frame()
        chunk = self.hot(kernel)
        self.post(kernel, root_id, chunk)
        def censor(payload):
            kept = tuple(r for r in payload.records
                         if r.label not in (frame_records.LABEL_MESSAGE_ADDED, LABEL_BODY))
            return HandlerResult.substitute(records=kept)
        handle = self.subscribe(kernel, FRAME_CAPTURED, censor, module='censor')
        first = context.try_capture_p_frame()
        print('\nsnap-08: bodies in censored frame =', len(self.bodies(first)))
        kernel.events  # noqa
        # отписаться: простейший путь — подписка вернула что-то? пробуем через состояние
        self._censor_off = True
        self.post(kernel, root_id, BinaryChunk(chunk._block, kernel.blocks, extension='bin'))
        # снимаем с выключенным цензором: подменяем функцию
        censor.__code__ = (lambda payload: None).__code__
        delta = context.try_capture_p_frame()
        b = self.bodies(delta)
        print('snap-08: next frame body forms =', [(self.body_form(r), r.fields[4][8] if self.body_form(r) != BODY_PAYLOAD_BYTES else 'bytes') for r in b])
