# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обмен ключами X25519 либы шифров ядра (`kernel/lib/cipher/x25519.py`; решение архитектора 26.10 по контейнерам —
вариант (а): ключ сеанса с контейнером вырабатывается обменом, по каналу не едет).

Векторы — RFC 7748 бит в бит: §5.2 (функция над скаляром и u-координатой, одиночные и итерированные), §6.1 (обмен
Алисы и Боба)."""
import unittest

from kernel.lib.cipher import x25519

ALICE_PRIVATE = bytes.fromhex('77076d0a7318a57d3c16c17251b26645df4c2f87ebc0992ab177fba51db92c2a')
ALICE_PUBLIC = bytes.fromhex('8520f0098930a754748b7ddcb43ef75a0dbf3a0d26381af4eba4a98eaa9b4e6a')
BOB_PRIVATE = bytes.fromhex('5dab087e624a8a4b79e17f8b83800ee66f3bb1292618b6fd1c2f8b27ff88e0eb')
BOB_PUBLIC = bytes.fromhex('de9edb7d7b7dc1b4d35b61c2ece435373f8343c85b78674dadfc7e146f882b4f')
SHARED = bytes.fromhex('4a5d9d5ba4ce2de1728e3bf480350f25e07e21c947d19e3376f09b3c1e161742')


class X25519VectorsTest(unittest.TestCase):
    def test_rfc_7748_5_2_single(self):
        for scalar, u, expected in (
                ('a546e36bf0527c9d3b16154b82465edd62144c0ac1fc5a18506a2244ba449ac4',
                 'e6db6867583030db3594c1a424b15f7c726624ec26b3353b10a903a6d0ab1c4c',
                 'c3da55379de9c6908e94ea4df28d084f32eccf03491c71f754b4075577a28552'),
                ('4b66e9d4d1b4673c5ad22691957d6af5c11b6421e0ea01d42ca4169e7918ba0d',
                 'e5210f12786811d3f4b7959d0538ae2c31dbe7106fc03c3efc4cd549c715a493',
                 '95cbde9476e8907d7aade45cb4b873f88b595a68799fa152e6f8f7647aac7957')):
            with self.subTest(scalar=scalar[:8]):
                self.assertEqual(x25519.x25519(bytes.fromhex(scalar), bytes.fromhex(u)).hex(), expected)

    def test_rfc_7748_5_2_iterated(self):
        k = u = (9).to_bytes(32, 'little')
        checkpoints = {1: '422c8e7a6227d7bca1350b3e2bb7279f7897b87bb6854b783c60e80311ae3079',
                       1000: '684cf59ba83309552800ef566f2f4d3c1c3887c49360e3875f2eb94d99532c51'}
        for step in range(1, 1001):
            k, u = x25519.x25519(k, u), k
            if step in checkpoints:
                self.assertEqual(k.hex(), checkpoints[step], f'итерация {step}')

    def test_rfc_7748_6_1_exchange(self):
        self.assertEqual(x25519.public_key(ALICE_PRIVATE), ALICE_PUBLIC)
        self.assertEqual(x25519.public_key(BOB_PRIVATE), BOB_PUBLIC)
        self.assertEqual(x25519.shared_secret(ALICE_PRIVATE, BOB_PUBLIC), SHARED)
        self.assertEqual(x25519.shared_secret(BOB_PRIVATE, ALICE_PUBLIC), SHARED)


class X25519RefusalsTest(unittest.TestCase):
    def test_wrong_lengths(self):
        for private, public in ((b'\x19' * 31, BOB_PUBLIC), (ALICE_PRIVATE, b'\x09' * 33)):
            with self.subTest(private=len(private), public=len(public)), self.assertRaises(ValueError):
                x25519.shared_secret(private, public)

    def test_small_order_point_gives_no_secret(self):
        """Точка малого порядка (здесь — ноль) даёт общий секрет из одних нулей: такой обмен — отказ (RFC 7748 §6.1),
        иначе подставной собеседник навязал бы известный ключ."""
        with self.assertRaises(ValueError):
            x25519.shared_secret(ALICE_PRIVATE, bytes(32))

    def test_high_bit_of_u_is_ignored(self):
        """Старший бит u-координаты маскируется (RFC 7748 §5)."""
        flipped = BOB_PUBLIC[:31] + bytes((BOB_PUBLIC[31] | 0x80,))
        self.assertEqual(x25519.shared_secret(ALICE_PRIVATE, flipped), SHARED)


if __name__ == '__main__':
    unittest.main()
