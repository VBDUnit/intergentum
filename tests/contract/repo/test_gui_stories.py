# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Инструмент `tools/gui_stories.py`: рассказы модулей о себе собираются в один Markdown и раскладываются обратно без
потерь; ошибки формата — с номером строки; пишутся только изменившиеся файлы; удаление — только с `--prune`.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import unittest

from tests._support import world
from tests.base import FmaosTestCase, ROOT
from tools import gui_stories

ABOUT = '''title = { ru = "Файлы", en = "Files" }
summary = { ru = "Даёт агентам руки для файлов: «кавычки» и \\\\ слэш.", en = "Gives agents hands for files." }
'''
SUBTITLES = '''[[line]]
ru = "Вложения ленты видны тулам как файлы"
en = "Feed attachments look like files to tools"

[[line]]
ru = "Рабочая папка у агентов общая"
en = "Agents share one working folder"
'''


class GuiStoriesTest(FmaosTestCase):
    def setUp(self):
        self.root = self.tmp_dir('gui-stories-')
        world.makedirs(os.path.join(self.root, 'tools'))
        world.write_bytes(os.path.join(self.root, 'tools', 'license_header.toml'),
                          world.read_bytes(os.path.join(ROOT, 'tools', 'license_header.toml')))
        for module in ('alpha', 'files'):
            world.makedirs(os.path.join(self.root, 'modules', module))
            world.write_text(os.path.join(self.root, 'modules', module, 'main.py'), '')
        gui = os.path.join(self.root, 'modules', 'files', '.gui')
        world.makedirs(os.path.join(gui, 'subtitles'))
        world.write_text(os.path.join(gui, 'about.toml'), ABOUT)
        world.write_text(os.path.join(gui, 'subtitles', 'main.toml'), SUBTITLES)

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    def collect(self):
        path, total, filled = gui_stories.collect(self.root, 'STORIES.md')
        self.assertEqual((total, filled), (2, 1))
        return world.read_text(path)

    def test_round_trip_keeps_texts_and_touches_nothing(self):
        text = self.collect()
        self.assertIn('## alpha', text, 'модуль без рассказа — пустая заготовка')
        self.assertIn('- summary.ru: Даёт агентам руки для файлов: «кавычки» и \\ слэш.', text)
        self.assertIn('2. ru: Рабочая папка у агентов общая', text)
        changes, warnings, kept = gui_stories.scatter(self.root, 'STORIES.md')
        self.assertEqual(warnings, [])
        self.assertEqual(kept, [])
        written = [path for _action, path in changes]
        self.assertEqual(sorted(os.path.relpath(p, self.root) for p in written),
                         ['modules/files/.gui/about.toml', 'modules/files/.gui/subtitles/main.toml'],
                         'файлы получают шапку лицензии — меняются один раз')
        about = world.read_toml(self.path('modules', 'files', '.gui', 'about.toml'))
        self.assertEqual(about['summary']['ru'], 'Даёт агентам руки для файлов: «кавычки» и \\ слэш.')
        self.assertEqual(len(world.read_toml(self.path('modules', 'files', '.gui', 'subtitles', 'main.toml'))['line']), 2)
        self.assertFalse(world.exists(self.path('modules', 'alpha', '.gui')), 'пустой рассказ не пишется')
        again, _, _ = gui_stories.scatter(self.root, 'STORIES.md')
        self.assertEqual(again, [], 'второй проход без правок ничего не пишет')
        self.assertEqual(self.collect(), text, 'сбор после раскладки — тот же текст')

    def test_edit_adds_a_story_and_new_subtitles(self):
        text = self.collect().replace(
            '## alpha\n\n### about\n- title.ru:\n- title.en:\n- summary.ru:\n- summary.en:\n\n### subtitles: main\n',
            '## alpha\n\n### about\n- title.ru: Альфа\n- title.en: Alpha\n- summary.ru: Пробный.\n'
            '- summary.en: A probe.\n\n### subtitles: main\n1. ru: Раз\n   en: One\n\n### subtitles: extra\n'
            '1. ru: Два\n   en: Two\n')
        world.write_text(self.path('STORIES.md'), text)
        changes, _, _ = gui_stories.scatter(self.root, 'STORIES.md', dry_run=True)
        self.assertIn(('создать', self.path('modules', 'alpha', '.gui', 'subtitles', 'extra.toml')), changes)
        self.assertFalse(world.exists(self.path('modules', 'alpha', '.gui')), 'проба ничего не пишет')
        gui_stories.scatter(self.root, 'STORIES.md')
        self.assertEqual(world.read_toml(self.path('modules', 'alpha', '.gui', 'about.toml'))['title'],
                         {'ru': 'Альфа', 'en': 'Alpha'})
        self.assertEqual(world.read_toml(self.path('modules', 'alpha', '.gui', 'subtitles', 'extra.toml'))['line'],
                         [{'ru': 'Два', 'en': 'Two'}])

    def test_missing_language_and_garbage_are_refused_with_a_line_number(self):
        text = self.collect()
        broken = text.replace('   en: Agents share one working folder\n', '')
        world.write_text(self.path('STORIES.md'), broken)
        with self.assertRaisesRegex(gui_stories.StoriesError, r'строка \d+: у фразы нет текста «en»'):
            gui_stories.scatter(self.root, 'STORIES.md')
        world.write_text(self.path('STORIES.md'), text.replace('### about\n- title.ru: Файлы', '### about\nчто-то'))
        with self.assertRaisesRegex(gui_stories.StoriesError, r'строка \d+'):
            gui_stories.scatter(self.root, 'STORIES.md')
        half = text.replace('- title.en: Files', '- title.en:')
        world.write_text(self.path('STORIES.md'), half)
        with self.assertRaisesRegex(gui_stories.StoriesError, 'files: about.title.en пусто'):
            gui_stories.scatter(self.root, 'STORIES.md')

    def test_removed_sections_go_only_with_prune(self):
        text = self.collect()
        gui_stories.scatter(self.root, 'STORIES.md')
        start = text.index('### subtitles: main', text.index('## files'))
        world.write_text(self.path('STORIES.md'), text[:start])
        changes, _, kept = gui_stories.scatter(self.root, 'STORIES.md')
        self.assertEqual(changes, [])
        self.assertEqual(kept, [self.path('modules', 'files', '.gui', 'subtitles', 'main.toml')])
        changes, _, _ = gui_stories.scatter(self.root, 'STORIES.md', prune=True)
        self.assertEqual(changes, [('удалить', self.path('modules', 'files', '.gui', 'subtitles', 'main.toml'))])
        self.assertFalse(world.exists(self.path('modules', 'files', '.gui', 'subtitles', 'main.toml')))

    def test_long_phrase_is_a_warning_not_a_refusal(self):
        text = self.collect().replace('Рабочая папка у агентов общая', 'длинно ' * 20)
        world.write_text(self.path('STORIES.md'), text)
        _changes, warnings, _kept = gui_stories.scatter(self.root, 'STORIES.md')
        self.assertEqual(len(warnings), 1)
        self.assertIn('subtitles/main №2 ru', warnings[0])

    def test_unknown_module_is_refused(self):
        text = self.collect() + '\n## ghost\n\n### about\n- title.ru: Призрак\n'
        world.write_text(self.path('STORIES.md'), text)
        with self.assertRaisesRegex(gui_stories.StoriesError, 'ghost'):
            gui_stories.scatter(self.root, 'STORIES.md')

    def test_written_toml_is_valid(self):
        self.collect()
        gui_stories.scatter(self.root, 'STORIES.md')
        self.assertIn('title', world.read_toml(self.path('modules', 'files', '.gui', 'about.toml')))


if __name__ == '__main__':
    unittest.main()
