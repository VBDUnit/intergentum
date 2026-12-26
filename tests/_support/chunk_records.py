# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Контрольные записи прежнего формата, в том числе с конфликтующими ID."""
from kernel.action_context import ActionFrame, FRAME_ATOMIC_OPERATION, frame_scope


def recorded_chunk(chunk, identifier):
    with frame_scope(ActionFrame(FRAME_ATOMIC_OPERATION, entity='test.fixture')):
        return chunk._restore_chunk_id(identifier)
