# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Одна заглушка секретного аргумента (концепт «Секретные аргументы тулов»; ТЗ
`TZ_secret_placeholder_single_source`, решения владельца 15.11): текст — одна строка на всю систему из реестра
служебных текстов ядра, всегда английская, без вариативности и переводов; узнавание значения-заглушки — предикат
того же реестра, собранный из операций слоя `kernel/lib/text_normalize.py`.

Здесь — контракт ядра: форма текста, выбор языка, предикат. То, что заглушка стоит в первом сообщении активности и
в её записи, проверяет `test_execution.py` (он сверяет именно эту константу), отказ распознавателя — его стенд и
золотая трасса 110."""
from kernel import language
from kernel.lib import text_normalize
from kernel.tools import SECRET_PLACEHOLDER, SECRET_PLACEHOLDER_MARKER, is_secret_placeholder, texts
from tests.contract.kernel.tools_manager._support import ToolsContractCase

STUB = SECRET_PLACEHOLDER['en']
#: Значение из трассы `larch_20261114_131021`: настоящий пароль, который модель должна прислать.
PASSWORD = 'password5t'


class StubTextTest(ToolsContractCase):
    def test_one_line_for_the_whole_system(self):
        self.assertEqual(tuple(SECRET_PLACEHOLDER), ('en',), 'ключей языка у заглушки быть не может: она одна')
        self.assertEqual(texts.pick(SECRET_PLACEHOLDER, 'ru'), STUB, 'язык системы не переводит заглушку')
        self.assertEqual(texts.pick(SECRET_PLACEHOLDER, 'de'), STUB)
        self.assertEqual(language.pick_text(SECRET_PLACEHOLDER, None), STUB)
        self.assertNotIn('|', STUB, 'комбинаторного шаблона у заглушки нет')
        self.assertNotIn('{', STUB)

    def test_yaml_safe_because_inserted_in_place(self):
        """Распознаватель вставляет заглушку по месту, не пере-сериализуя сообщение модели: скаляр остаётся в том
        обрамлении, которое выбрала модель, — текст не должен ломать YAML, JSON и XML вокруг себя."""
        self.assertNotIn('\n', STUB)
        self.assertNotIn(': ', STUB, 'в блок-скаляре это вложенное отображение')
        for char in ('"', "'", '#'):
            self.assertNotIn(char, STUB, 'ломает экранированные записи значения')
        self.assertNotIn(STUB[0], '[{')

    def test_marker_is_the_head_of_the_text(self):
        """Маркер — первая фраза эталона (в тексте она идёт сразу за открывающей скобкой): правится только вместе
        с предикатом и является его признаком по построению."""
        self.assertTrue(STUB.lstrip('<').startswith(SECRET_PLACEHOLDER_MARKER))
        self.assertTrue(texts.STUB_FORM.startswith(texts.MARKER_FORM), 'после приведения маркер тоже в начале')


class PredicateTest(ToolsContractCase):
    def test_the_stub_is_recognized(self):
        for value in (STUB,
                      STUB[1:-1],                                   # модель вернула текст без угловых скобок
                      STUB.lower(), STUB.upper(),
                      STUB.replace(' THE TOOL', '  THE\tTOOL'),     # повторы пробелов и табы внутри
                      '  %s  ' % STUB,                              # обрамляющие пробелы
                      '< %s >' % STUB[1:-1],                        # скобки с зазором от текста
                      SECRET_PLACEHOLDER_MARKER + ' — и другой конец, как у переопределённого шаблона'):
            self.assertTrue(is_secret_placeholder(value), 'заглушка должна узнаваться: %r' % value[:40])

    def test_a_real_value_is_not_the_stub(self):
        for value in (PASSWORD, '', '   ', '<> <>', None, b'', PASSWORD.encode(),
                      'this is a placeholder, not the value',       # слово есть, маркера нет
                      object()):
            self.assertFalse(is_secret_placeholder(value), 'не заглушка: %r' % (value,))

    def test_comparison_is_built_of_layer_operations(self):
        """Своего `re.sub`, `.lower()` и своего снятия скобок в предикате нет (general-coding §5.8): приведение —
        список операций слоя нормализации."""
        for name, options in texts.PLACEHOLDER_COMPARE:
            self.assertIn(name, text_normalize.OPERATIONS, 'операция приведения не из слоя: %s' % name)
            text_normalize.OPERATIONS[name]('проба', **options)     # операции вызываются именно так
        self.assertEqual(texts.placeholder_form('< %s  >  ' % STUB[1:-1].lower()), texts.STUB_FORM)
