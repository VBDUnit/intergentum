# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейт канона: канон неприкосновенен, а заход не выходит за свою область.

Источник: плашка дисциплины п.1 («каноны не правишь») и п.13 («правки документов — только руками»);
`master_plan` §1 п.4 и §2 п.3 («ядро read-only для сессий модулей; хеш-охрана + сторож в CI»).

Проверяются ЧИСТЫЕ функции охраны (сравнение хешей, разбор дифа по областям) и состояние репозитория:
канон запечатан и совпадает с печатью. Диф через git здесь не зовётся — он зависит от того, откуда
запущены тесты; его проверяет CI, а логика решения «своё/чужое» отделена от него специально.
"""
import io
import os
import unittest
from contextlib import redirect_stdout

from tests.base import ROOT, FmaosTestCase
from tools import canon_guard


class CanonSealTest(FmaosTestCase):
    """Печать канона."""

    def test_canon_matches_the_seal(self):
        """Каждый файл канона совпадает с манифестом: расхождение — правка без вердикта."""
        sealed, _ = canon_guard.load_manifest(ROOT)
        self.assertTrue(sealed, 'манифест канона пуст: канон не запечатан')
        changed, added, removed = canon_guard.compare(sealed, canon_guard.scan(ROOT))
        self.assertEqual((changed, added, removed), ([], [], []))

    def test_seal_history_names_a_verdict(self):
        """У каждой печати есть дата и id вердикта: молчаливых правок канона не бывает."""
        _, history = canon_guard.load_manifest(ROOT)
        self.assertTrue(history, 'история печатей пуста')
        for entry in history:
            self.assertTrue(entry.get('verdict', '').strip())
            self.assertTrue(entry.get('date', '').strip())

    def test_hash_ignores_line_endings(self):
        """Хеш канона одинаков при CRLF и LF: иначе печать с Windows никогда не сойдётся с CI.

        Git на Windows разворачивает файлы в CRLF, на Linux оставляет LF. Хешируем содержимое, а не
        байты на диске, — иначе охрана канона красит доску на ровном месте и учит игнорировать себя.
        """
        text = '# канон\nстрока\nещё строка\n'.encode('utf-8')
        self.assertEqual(canon_guard._digest(text), canon_guard._digest(text.replace(b'\n', b'\r\n')))

    def test_manifest_excludes_itself(self):
        """Манифест не хеширует сам себя — иначе печать никогда не сходилась бы с собой."""
        self.assertNotIn(
            os.path.join('docs_ru', 'canon', canon_guard.MANIFEST_NAME).replace(os.sep, '/'),
            canon_guard.scan(ROOT))

    def test_seal_without_verdict_refuses(self):
        """`seal` без вердикта отказывает и ничего не пишет."""
        before = canon_guard.load_manifest(ROOT)
        with redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(canon_guard.cmd_seal('', ROOT), 2)
        self.assertIn('вердикт', printed.getvalue(), 'отказ обязан объяснить причину')
        self.assertEqual(canon_guard.load_manifest(ROOT), before)

    def test_change_is_detected(self):
        """Изменение, добавление и исчезновение файла канона видны по отдельности."""
        sealed = {'docs_ru/canon/a.md': 'aaa', 'docs_ru/canon/b.md': 'bbb'}
        actual = {'docs_ru/canon/a.md': 'ZZZ', 'docs_ru/canon/c.md': 'ccc'}
        self.assertEqual(canon_guard.compare(sealed, actual),
                         (['docs_ru/canon/a.md'], ['docs_ru/canon/c.md'], ['docs_ru/canon/b.md']))


class SessionGuardTest(FmaosTestCase):
    """Сторож областей: что заход вправе менять."""

    def test_marker_declares_a_known_area(self):
        """Маркер захода на месте и объявляет известную область — иначе сторожить нечего."""
        area, tz = canon_guard.current_area(ROOT)
        self.assertIn(area, canon_guard.FORBIDDEN_BY_AREA)
        self.assertTrue(tz)

    def test_module_session_must_not_touch_kernel(self):
        """Ядро для захода модулей — read-only; линтеры тоже не его."""
        paths = ['modules/files/main.py', 'kernel/lock.py', 'sync/primitives.py', 'tools/lint/core.py']
        self.assertEqual(canon_guard.forbidden_changes('modules', paths),
                         ['kernel/lock.py', 'sync/primitives.py', 'tools/lint/core.py'])

    def test_kernel_session_must_not_touch_modules(self):
        """Заход ядра не правит модули; дамми-модули тестов лежат в `tests/` — их правит и заход ядра."""
        paths = ['kernel/lock.py', 'modules/files/main.py', 'tests/_dummies/dummy_module/main.py']
        self.assertEqual(canon_guard.forbidden_changes('kernel', paths), ['modules/files/main.py'])

    def test_tools_session_owns_the_toolchain(self):
        """Заход оснастки правит оснастку и тесты — чужих областей у него нет."""
        paths = ['tools/lint/core.py', 'tests/lint/test_rules.py', 'docs_ru/dev/registries/GLOSSARY.md']
        self.assertEqual(canon_guard.forbidden_changes('tools', paths), [])

    def test_unknown_area_guards_nothing(self):
        """Неизвестная область не «разрешает всё» молча — решение принимает вызывающий, не эта функция."""
        self.assertEqual(canon_guard.forbidden_changes('unknown', ['kernel/lock.py']), [])

    def test_marker_text_gives_area_and_tz(self):
        """Маркер читается из байтов (git отдаёт его из любого коммита); нет маркера — область не объявлена."""
        text = b'[session]\narea = "modules"\ntz = "TZ_x"\n'
        self.assertEqual(canon_guard.marker_from_text(text), ('modules', 'TZ_x'))
        self.assertEqual(canon_guard.marker_from_text(None), (None, None))


class CommitGuardTest(FmaosTestCase):
    """Сторож по коммитам: каждый коммит ветки проверяется областью маркера, действующего В ЭТОМ коммите.

    Заход из частей разных областей на одной ветке (1.14: ядро → модули → ядро → модули) иначе судился бы
    одной последней областью по всему дифу ветки — и часть ядра выглядела бы «чужой областью»; а база части
    в маркере (`[session].base`) перекрывалась явной базой CI. История маркера и есть перечень частей."""

    def _commit(self, sha, area, *paths, tz='TZ_x'):
        return canon_guard.CommitChange(sha, area, tz, tuple(paths))

    def test_parts_of_different_areas_each_judged_by_their_own_marker(self):
        commits = (self._commit('a1', 'kernel', 'kernel/channels/node.py', 'tools/lint/rules_imports.py'),
                   self._commit('b1', 'modules', 'modules/bootstrap/main.py', 'tests/stand/bootstrap/x.py'),
                   self._commit('a2', 'kernel', 'kernel/kernel.py'),
                   self._commit('b2', 'modules', 'modules/bootstrap/state.py'))
        self.assertEqual(canon_guard.commit_violations(commits), [])

    def test_commit_outside_its_area_is_named_with_its_sha(self):
        commits = (self._commit('a1', 'kernel', 'kernel/kernel.py'),
                   self._commit('b1', 'modules', 'modules/bootstrap/main.py', 'kernel/kernel.py'))
        bad = canon_guard.commit_violations(commits)
        self.assertEqual([(v.sha, v.area, v.path) for v in bad], [('b1', 'modules', 'kernel/kernel.py')])

    def test_commit_without_marker_or_with_unknown_area_is_refused(self):
        """Нет маркера или область неизвестна — отказ, а не «можно всё»: молчаливого пропуска нет."""
        bad = canon_guard.commit_violations((self._commit('c1', None, 'kernel/kernel.py'),
                                             self._commit('c2', 'gui', 'modules/x.py')))
        self.assertEqual([(v.sha, v.area) for v in bad], [('c1', None), ('c2', 'gui')])
        self.assertTrue(all(v.path is None for v in bad), 'отказ по коммиту целиком, не по пути')

    def test_toolchain_part_may_touch_the_linters(self):
        commits = (self._commit('t1', 'tools', 'tools/canon_guard.py', 'tools/lint/run.py'),)
        self.assertEqual(canon_guard.commit_violations(commits), [])

    def test_the_parts_summary_is_printable_in_the_console_codepage(self):
        """Перечень частей печатается в консоль кодировки оператора (Windows — `cp1251`) и появляется ровно там,
        где придраться не к чему: рамочный знак в нём валил бы ступень прогона тестов ложной причиной (заход
        15.11: ветка из трёх частей — ядро, модули, оснастка — умерла на печати чистой проверки)."""
        commits = (self._commit('k1', 'kernel', 'kernel/tools/texts.py'),
                   self._commit('m1', 'modules', 'modules/recognizer/texts.py'),
                   self._commit('m2', 'modules', 'modules/recognizer/schema.py'),
                   self._commit('t1', 'tools', 'tools/lint/rules_reuse.py'))
        self.assertEqual(canon_guard.parts_summary(commits), 'kernel (1) -> modules (2) -> tools (1)')
        self.assertEqual(canon_guard.parts_summary(()), 'коммитов нет')

if __name__ == '__main__':
    unittest.main()
