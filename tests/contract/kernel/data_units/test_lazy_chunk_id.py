# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Идентификатор чанка ленив и при укладке в ленту не трогается, если хвоста нет (ревизия 1.1–1.10, этап 5, F-13;
навык `data-units` §4)."""
from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
from kernel.entities.message import Message
from tests.contract.kernel.data_units._support import UnitsContractCase, as_module


class LazyChunkIdTest(UnitsContractCase):
    def test_plain_chunk_keeps_its_identifier_ungenerated_after_placement(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        _, root = self.room(kernel)
        plain = TextChunk('plain')
        named = TextChunk('named', identifier=new_identifier_with_custom_tail(ChunkId, 'report'))
        with as_module('a'):
            message_id = acts.kernel_add_message_atomic(root, Message((plain, named)))
            acts.kernel_append_chunk_atomic(root, message_id, TextChunk('appended'))
            stored = acts.kernel_get_message_atomic(root, message_id).chunks_non_atomic()
        self.assertFalse(plain.identifier_generated, 'укладка без хвоста id не генерирует')
        self.assertFalse(stored[2].identifier_generated)
        self.assertTrue(named.identifier_generated)
        self.assertEqual(stored[1].custom_tail, 'report')
