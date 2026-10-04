# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Каноническая нормализация подсказки типа во фрагмент имени эффектора (арх 043 §7; ТЗ 1.11г §2.7): нижний
регистр, `/` и любые недопустимые для имени символы → `_`. Одна функция на систему: две самописные нормализации в
разных местах дают тихое «анализатор не найден». Умолчания типа чанка без подсказки (ТЗ 1.11г §1 п.10)."""
from kernel.lib.type_hints import OCTET_STREAM, TEXT_PLAIN, normalize_type_hint
from tests.base import FmaosTestCase


class TypeHintTest(FmaosTestCase):
    def test_normalization(self):
        self.assertEqual(normalize_type_hint('image/png'), 'image_png')
        self.assertEqual(normalize_type_hint('Image/PNG'), 'image_png')
        self.assertEqual(normalize_type_hint('image/svg+xml'), 'image_svg_xml')
        self.assertEqual(normalize_type_hint('application/vnd.ms-excel'), 'application_vnd_ms_excel')
        self.assertEqual(normalize_type_hint('audio/pcm'), 'audio_pcm')

    def test_refuses_non_hints(self):
        for bad in ('', None, 5, 'картинка/png'):
            with self.subTest(bad=bad):
                with self.assertRaises((TypeError, ValueError)):
                    normalize_type_hint(bad)

    def test_defaults_of_chunks_without_hint(self):
        self.assertEqual(TEXT_PLAIN, 'text/plain')
        self.assertEqual(OCTET_STREAM, 'application/octet-stream')
