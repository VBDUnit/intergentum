# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Либа шифров ядра `kernel/lib/cipher/` (ТЗ `TZ_kernel_protected_settings` §2.1, §3): AES (блок и режим счётчика),
ChaCha20, HKDF-SHA256 и набор шифров 1 — каскад AES-256-CTR ⊕ ChaCha20 с подписью HMAC-SHA256 в конверте.

Векторы — данные стандартов, бит в бит, с адресом источника: FIPS-197 Приложение C (блок AES), NIST SP 800-38A
F.5.5 (AES-256 в режиме счётчика), RFC 8439 §2.3.2 и §2.4.2 (ChaCha20), RFC 5869 Приложение A (HKDF-SHA256)."""
import unittest

from kernel.lib.cipher import aes, chacha, kdf, suite

KEY_00_1F = bytes(range(32))


class AesTest(unittest.TestCase):
    def test_fips_197_appendix_c_blocks(self):
        plain = bytes.fromhex('00112233445566778899aabbccddeeff')
        for key, expected in ((bytes(range(16)), '69c4e0d86a7b0430d8cdb78070b4c55a'),               # C.1
                              (bytes(range(24)), 'dda97ca4864cdfe06eaf70a0ec0d7191'),               # C.2
                              (KEY_00_1F, '8ea2b7ca516745bfeafc49904b496089')):                     # C.3
            with self.subTest(bits=len(key) * 8):
                self.assertEqual(aes.encrypt_block(aes.expand_key(key), plain).hex(), expected)

    def test_sp_800_38a_f_5_5_ctr_aes256(self):
        key = bytes.fromhex('603deb1015ca71be2b73aef0857d77811f352c073b6108d72d9810a30914dff4')
        counter = bytes.fromhex('f0f1f2f3f4f5f6f7f8f9fafbfcfdfeff')
        plain = bytes.fromhex('6bc1bee22e409f96e93d7e117393172a' 'ae2d8a571e03ac9c9eb76fac45af8e51'
                              '30c81c46a35ce411e5fbc1191a0a52ef' 'f69f2445df4f9b17ad2b417be66c3710')
        expected = ('601ec313775789a5b7a7f504bbf3d228' 'f443e3ca4d62b59aca84e990cacaf5c5'
                    '2b0930daa23de94ce87017ba2d84988d' 'dfc9c58db67aada613c2dd08457941a6')
        stream = aes.ctr_keystream(key, counter, len(plain))
        self.assertEqual(bytes(a ^ b for a, b in zip(plain, stream)).hex(), expected)

    def test_ctr_counter_wraps_at_128_bits(self):
        """Счётчик — 128 бит big-endian: за `ff…ff` идёт `00…00`, как у SP 800-38A."""
        top = b'\xff' * 16
        schedule = aes.expand_key(KEY_00_1F)
        stream = aes.ctr_keystream(KEY_00_1F, top, 32)
        self.assertEqual(stream[16:], aes.encrypt_block(schedule, bytes(16)))

    def test_partial_length_and_bad_key(self):
        self.assertEqual(len(aes.ctr_keystream(KEY_00_1F, bytes(16), 5)), 5)
        self.assertEqual(aes.ctr_keystream(KEY_00_1F, bytes(16), 0), b'')
        with self.assertRaises(ValueError):
            aes.expand_key(bytes(31))
        with self.assertRaises(ValueError):
            aes.ctr_keystream(KEY_00_1F, bytes(15), 16)


class ChaChaTest(unittest.TestCase):
    def test_rfc_8439_2_3_2_block(self):
        nonce = bytes.fromhex('000000090000004a00000000')
        expected = ('10f1e7e4d13b5915500fdd1fa32071c4c7d1f4c733c068030422aa9ac3d46c4e'
                    'd2826446079faa0914c2d705d98b02a2b5129cd1de164eb9cbd083e8a2503c4e')
        self.assertEqual(chacha.block(KEY_00_1F, 1, nonce).hex(), expected)

    def test_rfc_8439_2_4_2_encryption(self):
        nonce = bytes.fromhex('000000000000004a00000000')
        plain = (b"Ladies and Gentlemen of the class of '99: If I could offer you only one tip for the future, "
                 b"sunscreen would be it.")
        expected = ('6e2e359a2568f98041ba0728dd0d6981e97e7aec1d4360c20a27afccfd9fae0b'
                    'f91b65c5524733ab8f593dabcd62b3571639d624e65152ab8f530c359f0861d8'
                    '07ca0dbf500d6a6156a38e088a22b65e52bc514d16ccf806818ce91ab7793736'
                    '5af90bbf74a35be6b40b8eedf2785e42874d')
        stream = chacha.keystream(KEY_00_1F, nonce, len(plain), counter=1)
        self.assertEqual(bytes(a ^ b for a, b in zip(plain, stream)).hex(), expected)

    def test_bad_sizes(self):
        with self.assertRaises(ValueError):
            chacha.keystream(bytes(31), bytes(12), 1)
        with self.assertRaises(ValueError):
            chacha.keystream(KEY_00_1F, bytes(8), 1)


class HkdfTest(unittest.TestCase):
    def test_rfc_5869_appendix_a(self):
        cases = (
            # A.1
            (b'\x0b' * 22, bytes(range(13)), bytes(range(0xf0, 0xfa)), 42,
             '077709362c2e32df0ddc3f0dc47bba6390b6c73bb50f9c3122ec844ad7c2b3e5',
             '3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf34007208d5b887185865'),
            # A.2
            (bytes(range(0x50)), bytes(range(0x60, 0xb0)), bytes(range(0xb0, 0x100)), 82,
             '06a6b88c5853361a06104c9ceb35b45cef760014904671014a193f40c15fc244',
             'b11e398dc80327a1c8e7f78c596a49344f012eda2d4efad8a050cc4c19afa97c59045a99cac7827271cb41c65e590e09'
             'da3275600c2f09b8367793a9aca3db71cc30c58179ec3e87c14c01d5c1f3434f1d87'),
            # A.3
            (b'\x0b' * 22, b'', b'', 42,
             '19ef24a32c717b167f33a91d6f648bdf96596776afdb6377ac434c1c293ccb04',
             '8da4e775a563c18f715f802a063c5a31b8a11f5c5ee1879ec3454e5f3c738d2d9d201395faa4b61a96c8'),
        )
        for index, (ikm, salt, info, length, prk, okm) in enumerate(cases, 1):
            with self.subTest(case=index):
                self.assertEqual(kdf.extract(salt, ikm).hex(), prk)
                self.assertEqual(kdf.expand(bytes.fromhex(prk), info, length).hex(), okm)
                self.assertEqual(kdf.hkdf(ikm, salt, info, length).hex(), okm)

    def test_length_ceiling(self):
        with self.assertRaises(ValueError):
            kdf.expand(bytes(32), b'', 255 * 32 + 1)


class SuiteTest(unittest.TestCase):
    MASTER = bytes(range(100, 132))

    def fresh(self, seed=7):
        return bytes((seed * 31 + i) % 256 for i in range(suite.FRESH_BYTES))

    def test_round_trip(self):
        for plain in (b'', b'x', b'token-1992-09-05', bytes(range(256)) * 41):
            with self.subTest(size=len(plain)):
                sealed = suite.seal(self.MASTER, plain, self.fresh())
                self.assertEqual(suite.open_sealed(self.MASTER, sealed), plain)

    def test_layout(self):
        sealed = suite.seal(self.MASTER, b'abc', self.fresh())
        self.assertEqual(sealed[:4], suite.MAGIC)
        self.assertEqual(sealed[4], suite.VERSION)
        self.assertEqual(sealed[5], suite.SUITE_CASCADE)
        self.assertEqual(len(sealed), suite.HEADER_BYTES + 3 + suite.TAG_BYTES)

    def test_every_flipped_bit_is_caught(self):
        sealed = suite.seal(self.MASTER, b'some secret value', self.fresh())
        for index in range(len(sealed)):
            for bit in (0, 7):
                broken = bytearray(sealed)
                broken[index] ^= 1 << bit
                with self.subTest(byte=index, bit=bit), self.assertRaises((suite.CipherIntegrityError,
                                                                            suite.CipherFormatError)):
                    suite.open_sealed(self.MASTER, bytes(broken))

    def test_wrong_master_and_truncation(self):
        sealed = suite.seal(self.MASTER, b'value', self.fresh())
        with self.assertRaises(suite.CipherIntegrityError):
            suite.open_sealed(bytes(32), sealed)
        for cut in (0, 3, suite.HEADER_BYTES, len(sealed) - 1):
            with self.subTest(cut=cut), self.assertRaises((suite.CipherFormatError, suite.CipherIntegrityError)):
                suite.open_sealed(self.MASTER, sealed[:cut])

    def test_unknown_suite_and_version(self):
        sealed = bytearray(suite.seal(self.MASTER, b'value', self.fresh()))
        for position in (4, 5):
            broken = bytearray(sealed)
            broken[position] = 0xEE
            with self.subTest(position=position), self.assertRaises(suite.CipherFormatError):
                suite.open_sealed(self.MASTER, bytes(broken))

    def test_both_layers_are_applied(self):
        """Каскад: шифротекст не равен ни голому AES-CTR, ни голому ChaCha20 на тех же ключах."""
        plain = bytes(64)
        fresh = self.fresh()
        sealed = suite.seal(self.MASTER, plain, fresh)
        body = sealed[suite.HEADER_BYTES:-suite.TAG_BYTES]
        keys = suite.derive_keys(self.MASTER, fresh[:suite.SALT_BYTES])
        aes_only = aes.ctr_keystream(keys.aes, fresh[suite.SALT_BYTES:suite.SALT_BYTES + 16], 64)
        chacha_only = chacha.keystream(keys.chacha, fresh[suite.SALT_BYTES + 16:], 64)
        self.assertNotEqual(body, aes_only)
        self.assertNotEqual(body, chacha_only)
        self.assertEqual(body, bytes(a ^ b for a, b in zip(aes_only, chacha_only)))

    def test_keys_are_independent_and_salted(self):
        keys = suite.derive_keys(self.MASTER, bytes(16))
        self.assertEqual(len({keys.aes, keys.chacha, keys.mac}), 3)
        self.assertNotEqual(keys, suite.derive_keys(self.MASTER, b'\x01' + bytes(15)))

    def test_fresh_must_have_exact_size(self):
        with self.assertRaises(ValueError):
            suite.seal(self.MASTER, b'x', bytes(suite.FRESH_BYTES - 1))
        with self.assertRaises(ValueError):
            suite.seal(bytes(31), b'x', self.fresh())


if __name__ == '__main__':
    unittest.main()
