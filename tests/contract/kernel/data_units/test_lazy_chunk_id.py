# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Идентификатор чанка ленив вне ленты и рождается при входе чанка в ленту — добавлением сообщения, дописыванием и
вставкой (ТЗ 1.15ж, пакет 6.8; вердикт 7.3(а); арх 010 «склейка и id» — заменяет прежнее правило F-13 «укладка id не
трогает»): у чанка в ленте id есть всегда, репортёр меты и снимки его не рождают."""
from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
from kernel.entities.message import Message
from tests.contract.kernel.data_units._support import UnitsContractCase, as_module


class LazyChunkIdTest(UnitsContractCase):
    def test_append_chunk_births_the_identifier(self):
        """Дописанный чанк входит в ленту — id рождён; вне ленты чанк держит ленивый."""
        kernel = self.make_units_kernel()
        acts = kernel.activities
        _, root = self.room(kernel)
        extra = TextChunk('extra')
        self.assertFalse(extra.identifier_generated, 'вне ленты id ленивый')
        with as_module('a'):
            message_id = acts.kernel_add_message_atomic(root, Message((TextChunk('first'),)))
            acts.kernel_append_chunk_atomic(root, message_id, extra)
        self.assertTrue(extra.identifier_generated, 'вход в ленту рождает id')

    def test_placement_births_the_identifier_and_keeps_custom_tails(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        _, root = self.room(kernel)
        plain = TextChunk('plain')
        named = TextChunk('named', identifier=new_identifier_with_custom_tail(ChunkId, 'report'))
        with as_module('a'):
            message_id = acts.kernel_add_message_atomic(root, Message((plain, named)))
            stored = acts.kernel_get_message_atomic(root, message_id).chunks_non_atomic()
        self.assertTrue(plain.identifier_generated, 'укладка рождает id и чанку без хвоста')
        self.assertIs(stored[0], plain)
        self.assertTrue(named.identifier_generated)
        self.assertEqual(stored[1].custom_tail, 'report')
