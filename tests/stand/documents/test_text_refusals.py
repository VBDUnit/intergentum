# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ошибки вызвавшего — отказ текстом агенту, а не исключение тула (навык tools §15), и тело не верит праву на слово:
имя автофигуры только из перечня (иначе — вставка в XML документа), цвет фона проверяется до пула, картинка не того
типа в `read_qr`, перегруз библиотеки кодов, легенда, флаг накопления и форма рядов диаграммы, тема графика.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import unittest

from tests.stand.documents._support import PPTX, DocumentsStandCase


class TextRefusalsStand(DocumentsStandCase):
    async def test_library_failure_names_the_requested_operation(self):
        word = self.docx('One.\n\nTwo.')
        self.assertEqual(await self.text('edit_document', file_path=(word,), at='paragraph:90'),
                         "Could not edit the document at 'paragraph:90'. paragraph 90 is outside 1..2")
        pdf = self.pdf('One page.')
        self.assertEqual(await self.text('split_pdf', file_path=(pdf,), pages='90'),
                         'Could not split the PDF.')

    async def test_unknown_autoshape_is_refused_not_written_into_markup(self):
        for shape in ('rect"/><p:sp a="', 'Rect', 'upArrow', ''):
            answer = await self.answer('add_office_shape', shape=shape)
            self.assertEqual(len(answer), 1, shape)
            self.assertFalse(hasattr(answer[0], 'try_read'), f'{shape!r}: документ собран')
            self.assertIn('autoshape', answer[0].text, shape)
        made = await self.answer('add_office_shape', shape=' roundRect ', text='шаг')
        self.assertEqual(made[0].type_hint, PPTX)

    async def test_bad_background_is_a_text_refusal(self):
        answer = await self.text('render_page', file_path=(self.pdf(),), background='red')
        self.assertIn('colour', answer)
        self.assertNotIn('Traceback', answer)

    async def test_read_qr_on_a_document_is_a_text_refusal(self):
        answer = await self.text('read_qr', image=(self.pdf(),))
        self.assertIn('not a picture', answer)

    async def test_overlong_codes_are_text_refusals(self):
        answer = await self.text('generate_qr', data='x' * 8000)
        self.assertIn('at most 7089', answer)
        answer = await self.text('generate_barcode', data='x' * 5000)
        self.assertIn('at most 200', answer)

    def test_heavy_code_inside_the_engine_is_a_refusal(self):
        with self.assertRaises(self.engine.Refusal) as caught:
            self.engine.code({'data': 'x' * 8000, 'symbology': 'qr'})
        self.assertEqual(caught.exception.key, 'too_heavy')

    async def test_office_chart_arguments_are_checked(self):
        answer = await self.text('add_office_chart', type='bar', series='A: [1, 2]', legend='bogus')
        self.assertIn('legend', answer)
        answer = await self.text('add_office_chart', type='bar', series='A: [1, 2]', stacked='yes')
        self.assertIn('stacked', answer)
        answer = await self.text('add_office_chart', type='bar', series='A: 5')
        self.assertIn('series', answer)
        made = await self.answer('add_office_chart', type='bar', series='A: [1, 2]', legend='Top', stacked='TRUE')
        self.assertTrue(hasattr(made[0], 'try_read'), getattr(made[0], 'text', None))

    async def test_unknown_theme_is_a_text_refusal(self):
        answer = await self.text('plot_chart', data='[1, 2, 3]', type='plot', theme='dark')
        self.assertIn('theme', answer)


if __name__ == '__main__':
    unittest.main()
