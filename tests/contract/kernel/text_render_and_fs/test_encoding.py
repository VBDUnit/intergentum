# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.12 §4 п.15: распознавание кодировки текста по образцу ≤ 2 КБ (арх 040 §6.3; записка §8).

Результат — `(имя кодека Python, уверенность 0–1)`: имя годится для `bytes.decode`. BOM, строгий UTF-8,
частотная эвристика однобайтовых кириллических, фолбэк latin-1.
"""
from tests.contract.kernel.text_render_and_fs._support import RenderContractCase

RUSSIAN = ('Съешь же ещё этих мягких французских булок, да выпей чаю. Система должна корректно работать '
           'с чужими файлами любой кодировки, а главный потребитель распознавания - модуль работы с файлами.')
LATIN = 'Le coeur a ses raisons que la raison ne connaît point; déjà vu, café, naïve, garçon.'


class DetectEncodingTest(RenderContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_render_kernel()

    def detect(self, sample):
        name, confidence = self.kernel.kernel_detect_text_encoding_non_atomic(sample)
        self.assertIsInstance(name, str)
        self.assertGreaterEqual(confidence, 0.0)
        self.assertLessEqual(confidence, 1.0)
        return name, confidence

    def assert_decodes(self, sample, text):
        name, _ = self.detect(sample)
        self.assertEqual(sample.decode(name), text, f'кодек {name!r}')
        return name

    def test_bom_variants(self):
        for codec in ('utf-8-sig', 'utf-16', 'utf-32'):
            sample = RUSSIAN[:60].encode(codec)
            name, confidence = self.detect(sample)
            self.assertEqual(sample.decode(name), RUSSIAN[:60], codec)
            self.assertEqual(confidence, 1.0)

    def test_utf32_bom_is_not_mistaken_for_utf16(self):
        sample = 'abc'.encode('utf-32-le')
        self.assertEqual(self.detect(b'\xff\xfe\x00\x00' + sample)[0].replace('-', '').lower()[:5], 'utf32')

    def test_strict_utf8(self):
        name, confidence = self.detect(RUSSIAN.encode('utf-8'))
        self.assertEqual(name, 'utf-8')
        self.assertGreaterEqual(confidence, 0.9)

    def test_utf8_cut_in_the_middle_of_a_character(self):
        sample = RUSSIAN.encode('utf-8')[:61]                  # 61-й байт — середина двухбайтовой буквы
        self.assertEqual(self.detect(sample)[0], 'utf-8')

    def test_ascii_is_utf8(self):
        self.assertEqual(self.detect(b'plain ascii text, nothing else')[0], 'utf-8')

    def test_single_byte_cyrillic(self):
        for codec in ('cp1251', 'koi8-r', 'cp866'):
            self.assertEqual(self.assert_decodes(RUSSIAN.encode(codec), RUSSIAN), codec)

    def test_latin_fallback(self):
        self.assertEqual(self.assert_decodes(LATIN.encode('latin-1'), LATIN), 'latin-1')

    def test_only_the_first_two_kilobytes_are_the_sample(self):
        sample = b'a' * 2048 + RUSSIAN.encode('cp1251')
        self.assertEqual(self.detect(sample)[0], 'utf-8')

    def test_empty_sample(self):
        name, confidence = self.detect(b'')
        self.assertEqual(name, 'utf-8')
        self.assertEqual(confidence, 0.0)

    def test_bytes_like_accepted_other_types_refused(self):
        self.assertEqual(self.detect(bytearray(b'abc'))[0], 'utf-8')
        self.assertEqual(self.detect(memoryview(b'abc'))[0], 'utf-8')
        with self.assertRaises(TypeError):
            self.kernel.kernel_detect_text_encoding_non_atomic('abc')
