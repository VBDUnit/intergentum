# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Кодеки base-N ядра (`kernel/lib/base_codecs.py`; арх 040 §6.3): байт в байт со stdlib для всех схем и длин
(там встречаются все варианты набивки), эталоны RFC 4648 §10, флаги схем, точные ошибки (вид и позиция), поток ⇔
разовый вызов на случайных разрезах, потолки до работы. Часть случаев — из тестов архивной библиотеки владельца."""
import base64 as std

from kernel.entities.random import IdentifierRandom
from kernel.lib import base_codecs as bc
from tests.base import FmaosTestCase

#: Все длины 0…39 и границы групп побольше: там встречаются все варианты набивки и хвостов.
LENGTHS = tuple(range(40)) + (63, 64, 65, 100, 255, 256, 1000)
STDLIB = {
    'base16': (std.b16encode, std.b16decode),
    'base32': (std.b32encode, std.b32decode),
    'base32hex': (std.b32hexencode, std.b32hexdecode),
    'base64': (std.b64encode, std.b64decode),
    'base64url': (std.urlsafe_b64encode, std.urlsafe_b64decode),
    'base85': (std.b85encode, std.b85decode),
    'ascii85': (std.a85encode, std.a85decode),
}


def sample(length, seed):
    """Детерминированные «случайные» байты (генератор ядра с зерном — внешнего мира в тесте нет)."""
    return IdentifierRandom(seed=seed + 1).next_bytes(length)


def chunks(data, seed, widest=9):
    """Нарезка на куски случайной длины 0…widest (пустые куски тоже — поток обязан их переварить)."""
    rng = IdentifierRandom(seed=seed + 7)
    out = []
    position = 0
    while position < len(data):
        width = rng.next_below(widest + 1)
        out.append(data[position:position + width])
        position += width
    return out


class AgainstStdlibTest(FmaosTestCase):
    def test_every_scheme_every_length_byte_for_byte(self):
        for length in LENGTHS:
            data = sample(length, length)
            for scheme, (encode, decode) in STDLIB.items():
                text = bc.encode(data, scheme)
                self.assertEqual(text, encode(data).decode('ascii'), (scheme, length))
                self.assertEqual(bc.decode(text, scheme), data, (scheme, length))
                self.assertEqual(decode(text), data, (scheme, length))

    def test_zero_groups_and_shortcuts(self):
        zeros = b'\x00' * 12
        self.assertEqual(bc.encode(zeros, 'ascii85'), std.a85encode(zeros).decode())
        self.assertEqual(bc.decode(bc.encode(zeros, 'ascii85'), 'ascii85'), zeros)
        spaces = b'    ' * 3
        folded = std.a85encode(spaces, foldspaces=True).decode()
        self.assertEqual(bc.encode(spaces, 'ascii85', foldspaces=True), folded)
        self.assertEqual(bc.decode(folded, 'ascii85', foldspaces=True), spaces)


class Rfc4648VectorsTest(FmaosTestCase):
    """RFC 4648 §10 — эталонные векторы."""

    VECTORS = (
        (b'', '', '', '', ''),
        (b'f', '66', 'MY======', 'CO======', 'Zg=='),
        (b'fo', '666F', 'MZXQ====', 'CPNG====', 'Zm8='),
        (b'foo', '666F6F', 'MZXW6===', 'CPNMU===', 'Zm9v'),
        (b'foob', '666F6F62', 'MZXW6YQ=', 'CPNMUOG=', 'Zm9vYg=='),
        (b'fooba', '666F6F6261', 'MZXW6YTB', 'CPNMUOJ1', 'Zm9vYmE='),
        (b'foobar', '666F6F626172', 'MZXW6YTBOI======', 'CPNMUOJ1E8======', 'Zm9vYmFy'),
    )

    def test_vectors(self):
        for data, b16, b32, b32hex, b64 in self.VECTORS:
            for scheme, text in (('base16', b16), ('base32', b32), ('base32hex', b32hex), ('base64', b64)):
                self.assertEqual(bc.encode(data, scheme), text, (scheme, data))
                self.assertEqual(bc.decode(text, scheme), data, (scheme, data))


class FlagsTest(FmaosTestCase):
    def test_altchars(self):
        for length in (0, 1, 2, 3, 17, 100):
            data = sample(length, length + 500)
            text = std.b64encode(data, b'.,').decode()
            self.assertEqual(bc.encode(data, 'base64', altchars=b'.,'), text)
            self.assertEqual(bc.decode(text, 'base64', altchars='.,'), data)

    def test_pad_for_85(self):
        for length in (0, 1, 5, 9, 33):
            data = sample(length, length)
            self.assertEqual(bc.encode(data, 'base85', pad=True), std.b85encode(data, pad=True).decode())
            self.assertEqual(bc.encode(data, 'ascii85', pad=True), std.a85encode(data, pad=True).decode())

    def test_adobe_and_wrapcol_match_stdlib(self):
        for length in (0, 3, 7, 8, 40, 60, 300):
            data = sample(length, length + 3)
            for wrap in (0, 1, 2, 3, 10, 20, 76):
                for adobe in (False, True):
                    text = std.a85encode(data, wrapcol=wrap, adobe=adobe).decode()
                    self.assertEqual(bc.encode(data, 'ascii85', wrapcol=wrap, adobe=adobe), text, (length, wrap))
                    self.assertEqual(bc.decode(text, 'ascii85', adobe=adobe), data, (length, wrap))

    def test_base64_wrapcol_and_unpadded(self):
        data = sample(100, 1)
        wrapped = bc.encode(data, 'base64', wrapcol=76)
        self.assertEqual(wrapped.split('\n')[0], std.b64encode(data).decode()[:76])
        self.assertEqual(bc.decode(wrapped, 'base64'), data)                  # переводы строк — не данные
        bare = bc.encode(data[:4], 'base64url', padding=False)
        self.assertNotIn('=', bare)
        self.assertEqual(bc.decode(bare, 'base64url', padding=False), data[:4])

    def test_casefold_and_map01(self):
        data = b'casefold check'
        self.assertEqual(bc.decode(std.b32encode(data).lower(), 'base32', casefold=True), data)
        self.assertEqual(bc.decode(std.b16encode(data).lower(), 'base16', casefold=True), data)
        text = std.b32encode(b'hello world').replace(b'I', b'1')
        self.assertEqual(bc.decode(text, 'base32', map01='I'), std.b32decode(text, map01=b'I'))
        self.assertEqual(bc.encode(b'\xab', 'base16', lower=True), 'ab')

    def test_validate_false_drops_foreign_symbols(self):
        self.assertEqual(bc.decode('QUJD*REQ=', 'base64', validate=False), std.b64decode(b'QUJD*REQ='))

    def test_str_and_bytes_inputs(self):
        self.assertEqual(bc.decode(b'QUJD', 'base64'), b'ABC')
        self.assertEqual(bc.encode(bytearray(b'abc'), 'base64'), 'YWJj')

    def test_unknown_scheme_and_option(self):
        with self.assertRaises(ValueError):
            bc.encode(b'x', 'base62')
        with self.assertRaises(TypeError):
            bc.encode(b'x', 'base16', padding=False)
        with self.assertRaises(ValueError):
            bc.encode(b'x', 'base64', altchars=b'-')


class ErrorsTest(FmaosTestCase):
    def assert_error(self, text, scheme, kind, position, **options):
        with self.assertRaises(bc.BaseDecodeError) as caught:
            bc.decode(text, scheme, **options)
        self.assertEqual((caught.exception.kind, caught.exception.position), (kind, position), str(caught.exception))
        self.assertIsInstance(caught.exception, ValueError)

    def test_alphabet(self):
        self.assert_error('ZZ', 'base16', 'alphabet', 0)
        self.assert_error('QUJ$RA==', 'base64', 'alphabet', 3)
        self.assert_error('QUJD*RA==', 'base64', 'alphabet', 4)
        self.assert_error('abc', 'base16', 'alphabet', 0)                    # строчные — только с casefold
        self.assert_error('привет', 'base64', 'alphabet', 0)

    def test_padding_and_length(self):
        self.assert_error('QUJD=A==', 'base64', 'padding', 5)
        self.assert_error('QUJ', 'base64', 'padding', 3)
        self.assert_error('Q', 'base64', 'length', 1, padding=False)
        self.assert_error('abc'.upper(), 'base16', 'length', 3)
        self.assert_error('MFRA====X', 'base32', 'padding', 8)

    def test_positions_count_whitespace(self):
        self.assert_error('QU JD\nR$==', 'base64', 'alphabet', 7)

    def test_range_and_shortcuts(self):
        self.assert_error('~~~~~', 'base85', 'range', 0)
        self.assert_error('s8W-"', 'ascii85', 'range', 0)
        self.assert_error('!!z!!', 'ascii85', 'alphabet', 2)

    def test_framing(self):
        self.assert_error('abcd', 'ascii85', 'framing', 0, adobe=True)
        self.assert_error('<~87cURD]i,"Ebo80', 'ascii85', 'framing', 17, adobe=True)


class StreamTest(FmaosTestCase):
    """Поток ⇔ разовый вызов байт в байт на случайных разрезах (вкл. пустые порции)."""

    def test_stream_equals_one_shot(self):
        variants = [(scheme, {}) for scheme in STDLIB] + [
            ('base64', {'wrapcol': 7}), ('base64url', {'padding': False}), ('base32', {'padding': False}),
            ('base16', {'lower': True}), ('ascii85', {'adobe': True, 'wrapcol': 5}),
            ('ascii85', {'foldspaces': True}), ('base85', {'pad': True}), ('ascii85', {'pad': True})]
        decode_options = {'wrapcol': None, 'lower': None, 'pad': None}
        for length in (0, 1, 2, 3, 4, 5, 13, 64, 200):
            data = sample(length, length + 11) if length % 2 else b'\x00' * length + b'    ' * (length // 3)
            for scheme, options in variants:
                text = bc.encode(data, scheme, **options)
                encoder = bc.create_encoder(scheme, **options)
                streamed = ''.join(encoder.feed(piece) for piece in chunks(data, length)) + encoder.finish()
                self.assertEqual(streamed, text, (scheme, options, length))
                parse = {key: value for key, value in options.items() if key not in decode_options}
                if options.get('lower'):
                    parse['casefold'] = True                                 # строчные hex — разбор с casefold
                decoder = bc.create_decoder(scheme, **parse)
                pieces = chunks(text.encode('ascii'), length + 1)
                parsed = b''.join(decoder.feed(piece) for piece in pieces) + decoder.finish()
                if 'pad' in options:
                    self.assertTrue(parsed.startswith(data), (scheme, options, length))
                else:
                    self.assertEqual(parsed, data, (scheme, options, length))

    def test_stream_head_without_tail(self):
        data = sample(3000, 5)
        decoder = bc.create_decoder('base64')
        head = decoder.feed(bc.encode(data, 'base64')[:400])
        self.assertEqual(head, data[:300])                                   # развернули шапку, остальное не тронуто

    def test_stream_error_positions_are_in_stream_coordinates(self):
        decoder = bc.create_decoder('base64')
        decoder.feed('QUJD')
        with self.assertRaises(bc.BaseDecodeError) as caught:
            decoder.feed('QU$D')
        self.assertEqual((caught.exception.kind, caught.exception.position), ('alphabet', 6))

    def test_after_padding_only_padding(self):
        decoder = bc.create_decoder('base64')
        decoder.feed('QQ=')
        with self.assertRaises(bc.BaseDecodeError) as caught:
            decoder.feed('=A')
        self.assertEqual((caught.exception.kind, caught.exception.position), ('padding', 4))

    def test_adobe_terminator_split_across_portions(self):
        text = std.a85encode(b'split', adobe=True).decode()
        decoder = bc.create_decoder('ascii85', adobe=True)
        self.assertEqual(decoder.feed(text[:-1]) + decoder.feed(text[-1:]) + decoder.finish(), b'split')

    def test_closed_stream_refuses(self):
        encoder = bc.create_encoder('base64')
        encoder.finish()
        with self.assertRaises(bc.BaseDecodeError):
            encoder.feed(b'x')


class LimitsTest(FmaosTestCase):
    """Потолки — до работы: огромный вход отвергается без разбора (оценка по длине, не по результату)."""

    def test_output_estimate_refused_before_work(self):
        saved = bc.MAX_OUTPUT
        bc.MAX_OUTPUT = 1000
        try:
            with self.assertRaises(bc.BaseLimitError):
                bc.decode('z' * 300, 'ascii85')                               # 300 символов → 1200 байт
            with self.assertRaises(bc.BaseLimitError):
                bc.encode(b'x' * 800, 'base64')
            self.assertEqual(bc.decode('z' * 200, 'ascii85'), b'\x00' * 800)
        finally:
            bc.MAX_OUTPUT = saved

    def test_input_refused_before_work(self):
        saved = bc.MAX_INPUT
        bc.MAX_INPUT = 16
        try:
            with self.assertRaises(bc.BaseLimitError):
                bc.decode('QUJD' * 5, 'base64')
            with self.assertRaises(bc.BaseLimitError):
                bc.create_decoder('base64').feed('QUJD' * 5)
        finally:
            bc.MAX_INPUT = saved
