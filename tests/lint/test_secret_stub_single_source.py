# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Один источник текста заглушки секретного аргумента (концепт «Секретные аргументы тулов»; ТЗ
`TZ_secret_placeholder_single_source` §8, решение владельца 15.11, В5): маркер написан ровно в файле-владельце
`kernel/tools/texts.py`; вторая строка того же смысла — второй образец, который модель возвращает как значение
(трасса `larch_20261114_131021`). Правило по репозиторию целиком, поэтому тест — прогон на временном дереве, а не
пара `bad.py`/`good.py` (образец — `tests/lint/test_pause_aware.py`)."""
import os
import shutil
import tempfile

from tests.base import FmaosTestCase, ROOT
from tools.lint import rules_reuse

#: Фейковый маркер временного дерева: тест доказывает, что линтер берёт маркер из литерала владельца, а не знает
#: его наизусть.
MARKER = 'SYSTEM-EDITED HISTORY'
OWNER = f"""SECRET_PLACEHOLDER = {{'en': '<{MARKER} — THIS IS A PLACEHOLDER, NOT THE VALUE YOU SENT>'}}
SECRET_PLACEHOLDER_MARKER = '{MARKER}'
"""
COPY = f"""def stub():
    return '«{MARKER.lower()}» — сюда второй раз писали текст заглушки'
"""
BANK = f'''[texts]
"secret_stub" = "<{MARKER} — тут был второй образец>"
'''


class SecretStubSingleSourceTest(FmaosTestCase):
    def setUp(self):
        super().setUp()
        self.root = tempfile.mkdtemp(prefix='secret-stub-')
        self.addCleanup(shutil.rmtree, self.root, True)
        self.write(rules_reuse.STUB_OWNER, OWNER)

    def write(self, rel, text):
        path = os.path.join(self.root, *rel.split('/'))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as stream:
            stream.write(text)
        return path

    def check(self, root=None):
        """Нарушения правила по дереву: `файл:строка пояснение` — как их печатает прогон. Разобранные файлы
        правилу не нужны: банки текстов и `settings.toml` — не питон, их среди них нет."""
        return [f'{v.rel}:{v.line} {v.detail}' for v in rules_reuse.check_stub_single_source(root or self.root, ())]

    def test_the_owner_file_alone_is_silent(self):
        """Владелец пишет маркер дважды (текст и константа) и это не нарушение: он и есть единственное место."""
        self.write('kernel/lib/text_normalize.py', 'def normalize(text, operations):\n    return text\n')
        self.assertEqual(self.check(), [])

    def test_a_second_copy_in_module_code_is_refused(self):
        self.write('modules/demo/texts.py', COPY)
        found = self.check()
        self.assertEqual(len(found), 1, found)
        self.assertIn('modules/demo/texts.py:2', found[0])
        self.assertIn(rules_reuse.STUB_OWNER, found[0])

    def test_a_second_copy_in_module_data_is_refused(self):
        """Именно так второй образец и жил: в `settings.toml` распознавателя, а не в коде."""
        self.write('modules/demo/settings.toml', BANK)
        found = self.check()
        self.assertEqual(len(found), 1, found)
        self.assertIn('modules/demo/settings.toml:2', found[0])

    def test_the_case_and_the_folded_markers_do_not_hide_a_copy(self):
        """Сверка приведена к нижнему регистру: переписанная в нижнем регистре строка — тот же образец."""
        self.write('modules/demo/texts.py', COPY.replace(MARKER.lower(), MARKER.lower().replace(' ', '')))
        self.write('modules/demo/lower.py', COPY)
        self.assertEqual(len(self.check()), 1, 'слитный маркер — не заглушка, регистр — нет')

    def test_a_copy_outside_the_system_is_not_judged(self):
        """Тесты — фикстуры, документация описывает механику словами: ловить текст там — ложное срабатывание."""
        self.write('tests/stand/demo/test_stub.py', COPY)
        self.write('docs_ru/canon/concept/stub.md', COPY)
        self.write('tools/demo_tool.py', COPY)
        self.assertEqual(self.check(), [])

    def test_a_missing_owner_is_a_refusal_not_silence(self):
        shutil.rmtree(os.path.join(self.root, 'kernel'))
        found = self.check()
        self.assertEqual(len(found), 1, found)
        self.assertIn('не найден', found[0])

    def test_an_unreadable_marker_constant_is_a_refusal(self):
        for case, text in (('нет константы', "SECRET_PLACEHOLDER = {'en': 'текст'}\n"),
                           ('не литерал', 'SECRET_PLACEHOLDER_MARKER = MARKER\n'),
                           ('пустая строка', "SECRET_PLACEHOLDER_MARKER = ''\n")):
            with self.subTest(case=case):
                self.write(rules_reuse.STUB_OWNER, text)
                self.write('modules/demo/texts.py', COPY)
                found = self.check()
                self.assertEqual(len(found), 1, found)
                self.assertIn(rules_reuse.STUB_OWNER, found[0])

    def test_the_repository_is_silent(self):
        """Скрепка: в репозитории действительно один текст — сжатие и распознаватель берут его из ядра."""
        self.assertEqual([v.format() for v in rules_reuse.check_stub_single_source(ROOT, ())], [])
