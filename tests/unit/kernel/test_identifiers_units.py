# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Unit-тесты захода 1.2: PRNG, словари, фабрика по виду, кодек хвоста, контейнер подписок."""
from kernel.entities import words
from kernel.entities.base import MutableObjectWithSubscribers
from kernel.entities.identifiers import (KINDS, ChunkId, Identifier, IdentifierError, MessageId, _decode_tail,
                                         _encode_tail, new_id)
from kernel.entities.random import IdentifierRandom
from tests.contract.kernel.kernel_lock_and_context._support import KernelContractCase


class _WithKernel(KernelContractCase):
    """Идентификаторы порождаются только при живом ядре: зерно и время — актами (арх 005)."""

    def setUp(self):
        super().setUp()
        self.make_kernel()


class RandomTest(_WithKernel):
    def test_seeded_generator_is_deterministic_and_bounded(self):
        first, second = IdentifierRandom(seed=12345), IdentifierRandom(seed=12345)
        self.assertEqual([first.next_u64() for _ in range(5)], [second.next_u64() for _ in range(5)])
        self.assertTrue(all(0 <= first.next_below(7) < 7 for _ in range(1000)))
        self.assertEqual(len(first.next_bytes(13)), 13)
        with self.assertRaises(ValueError):
            first.next_below(0)

    def test_distribution_is_spread(self):
        generator = IdentifierRandom(seed=1)
        counts = [0] * 16
        for _ in range(16000):
            counts[generator.next_below(16)] += 1
        self.assertTrue(all(700 < c < 1300 for c in counts), counts)


class WordsTest(_WithKernel):
    def test_dictionaries_meet_canon(self):
        words.validate_words()
        self.assertGreaterEqual(len(words.NOUNS), words.MIN_NOUNS)
        self.assertGreaterEqual(len(words.ADJECTIVES), words.MIN_ADJECTIVES)


class FactoryTest(_WithKernel):
    def test_new_id_by_kind_or_prefix(self):
        self.assertIsInstance(new_id('msg'), MessageId)
        self.assertIsInstance(new_id(ChunkId), ChunkId)
        with self.assertRaises(IdentifierError):
            new_id('nope')
        with self.assertRaises(IdentifierError):
            new_id(str)
        with self.assertRaises(TypeError):
            Identifier('msg_cherry_1314223481_k9x_blue_orange')
        self.assertEqual(set(KINDS), {'msg', 'chunk', 'agent', 'tool', 'room', 'mod', 'evt'})
        self.assertEqual(repr(MessageId('msg_cherry_1314223481_k9x_blue_orange')),
                         "MessageId('msg_cherry_1314223481_k9x_blue_orange')")


class TailCodecTest(_WithKernel):
    def test_round_trip_and_refusals(self):
        for text in ('a', 'ab', 'abc', 'отчёт', 'x' * 255):
            self.assertEqual(_decode_tail(_encode_tail(text)), text)
        self.assertNotIn('=', _encode_tail('abc'))
        with self.assertRaises(ValueError):
            _decode_tail('a')
        with self.assertRaises(ValueError):
            _decode_tail('ab+')


class SubscribersUnitTest(_WithKernel):
    def test_container_query_and_idempotent_subscribe(self):
        class Node(MutableObjectWithSubscribers):
            __slots__ = ()
        child, parent = Node(), Node()
        self.assertIsNone(child.container())
        child.subscribe(parent)
        child.subscribe(parent)
        self.assertIs(child.container(), parent)
        self.assertEqual(child.subscribers_count(), 1)
        child.unsubscribe(parent)
        self.assertIsNone(child.container())
