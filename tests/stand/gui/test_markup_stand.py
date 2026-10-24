# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Либа `markup` модуля gui (ТЗ gui §13; канон `appendix_gui_settings_markup.md`): места значений в тексте, блоки `#@`
и их цели (шапка, ключ, секция, «про запас», сирота, пустая строка рвёт, комментарий — нет), маска секретов и обратная
подстановка — остальной текст байт в байт; настоящие файлы настроек репозитория разбираются целиком."""
import glob
import importlib.util
import os
import sys
import tomllib
import unittest

from tests.base import ROOT


def _load_lib():
    """Либа — отдельным пакетом прямо из папки модуля: импорт `modules.gui` здесь занял бы имя пакета, под которым
    стенд грузит свою копию модуля (одно имя — одна папка на процесс)."""
    folder = os.path.join(ROOT, 'modules', 'gui', 'lib', 'markup')
    spec = importlib.util.spec_from_file_location('gui_markup_under_test', os.path.join(folder, '__init__.py'),
                                                  submodule_search_locations=[folder])
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


_lib = _load_lib()
MASK, MarkupSyntaxError, MaskWithoutValueError = _lib.MASK, _lib.MarkupSyntaxError, _lib.MaskWithoutValueError
blocks, mask, scan, unmask = _lib.blocks, _lib.mask, _lib.scan, _lib.unmask

SAMPLE = '''#@ title = { ru = "Пробник", en = "Probe" }
#@ tabs = [ { id = "main", ru = "Основное", en = "General" } ]

#@ title = { ru = "Модель", en = "Model" }
# обычный комментарий блок не рвёт
model = "big"   # хвост
#@ type = "secret"
api_key = "sk-real-1"
#@ type = "secret"
empty_key = ""
#@ type = "variant"
#@ values = ["plain", "vault"]
#@ fields = "vault.params"
#@ variants.vault.password = { type = "secret" }
store = "vault"

#@ key = "server.users"
#@ type = "entities"
#@ template.token = { type = "secret", default = "" }

#@ type = "entities"
#@ template.token = { type = "secret", default = "" }
#@ template.family = { default = "openai" }
[providers]

[providers.main]
family = "anthropic"
token = 'tok-main'

[providers.side]
family = "local"
token = """tok
side"""

[vault.params]
password = "pw-1"
note = "не секрет"

#@ title = "оторван"

[tail]
list = [ "a", # комментарий внутри
  { k = "v" } ]
'''


class ScanTest(unittest.TestCase):
    def test_leaves_have_paths_and_exact_places(self):
        result = scan(SAMPLE)
        leaf = result.leaves[('providers', 'main', 'token')]
        self.assertEqual(SAMPLE[leaf.start:leaf.end], "'tok-main'")
        self.assertEqual(result.leaves[('tail', 'list', 1, 'k')].raw, '"v"')
        self.assertEqual(result.leaves[('providers', 'side', 'token')].raw, '"""tok\nside"""')
        self.assertEqual(result.leaves[('model',)].raw, '"big"')

    def test_array_of_tables_get_indexes(self):
        result = scan('[[u]]\nname = "a"\n[[u]]\nname = "b"\n[u.sub]\nx = 1\n')
        self.assertEqual(sorted(result.leaves), [('u', 0, 'name'), ('u', 1, 'name'), ('u', 1, 'sub', 'x')])

    def test_quoted_and_dotted_keys(self):
        result = scan('[a."b.c"]\n"x\\u0041" . y = 1\n')
        self.assertEqual(list(result.leaves), [('a', 'b.c', 'xA', 'y')])

    def test_not_toml_names_the_line(self):
        with self.assertRaises(MarkupSyntaxError) as caught:
            scan('a = 1\nb = "open\n')
        self.assertEqual(caught.exception.line, 2)


class BlocksTest(unittest.TestCase):
    def test_targets(self):
        found = {(block.kind, block.path) for block in blocks(scan(SAMPLE))}
        self.assertIn(('header', ()), found)
        self.assertIn(('key', ('model',)), found, 'комментарий между блоком и ключом блок не рвёт')
        self.assertIn(('spare', ('server', 'users')), found)
        self.assertIn(('section', ('providers',)), found)
        self.assertIn(('key', ('store',)), found)
        self.assertIn(('orphan', ()), found, 'пустая строка рвёт')

    def test_broken_body_is_an_error_not_a_crash(self):
        block = blocks(scan('#@ title = \n#@ type = "x"\nk = 1\n'))[0]
        self.assertEqual((block.kind, block.path, block.data), ('key', ('k',), {}))
        self.assertTrue(block.error)


class MaskTest(unittest.TestCase):
    def test_secrets_are_masked_everything_else_is_byte_for_byte(self):
        masked = mask(SAMPLE)
        for secret in ('sk-real-1', 'tok-main', 'tok\nside', 'pw-1'):
            self.assertNotIn(secret, masked)
        self.assertIn('empty_key = ""', masked, 'пустой секрет — «не задан», не маска')
        self.assertIn('note = "не секрет"', masked)
        self.assertIn('model = "big"   # хвост', masked)
        self.assertEqual(masked.count(MASK), 4)
        data = tomllib.loads(masked)
        self.assertEqual(data['providers']['side']['token'], MASK)
        self.assertEqual(masked.replace(f'"{MASK}"', '').count('\n'), SAMPLE.count('\n') - 1,
                         'многострочный секрет стал одной строкой; прочие строки на месте')

    def test_unmask_restores_unchanged_and_keeps_new_values(self):
        masked = mask(SAMPLE)
        edited = masked.replace('model = "big"', 'model = "small"').replace(
            f'password = "{MASK}"', 'password = "pw-2"')
        restored = unmask(edited, SAMPLE)
        self.assertEqual(restored, SAMPLE.replace('model = "big"', 'model = "small"').replace('"pw-1"', '"pw-2"'))

    def test_round_trip_is_identity(self):
        self.assertEqual(unmask(mask(SAMPLE), SAMPLE), SAMPLE)

    def test_mask_without_previous_value_is_refused(self):
        edited = mask(SAMPLE) + f'\n[providers.new]\ntoken = "{MASK}"\n'
        with self.assertRaises(MaskWithoutValueError):
            unmask(edited, SAMPLE)

    def test_markup_removed_in_text_mode_still_restores(self):
        edited = mask(SAMPLE).replace('#@ type = "secret"\napi_key', 'api_key')
        self.assertIn('api_key = "sk-real-1"', unmask(edited, SAMPLE))


class RepositorySettingsTest(unittest.TestCase):
    def test_every_settings_file_scans_and_round_trips(self):
        paths = glob.glob(os.path.join(ROOT, 'modules', '*', 'settings.toml'))
        paths.append(os.path.join(ROOT, 'kernel', 'settings.toml'))
        checked = 0
        for path in paths:
            if not os.path.exists(path):
                continue
            with open(path, encoding='utf-8') as stream:
                text = stream.read()
            with self.subTest(path=os.path.relpath(path, ROOT)):
                result = scan(text)
                self.assertEqual(sorted(result.leaves), sorted(result.leaves), 'разобран')
                self.assertEqual(unmask(mask(text), text), text)
                self.assertEqual(tomllib.loads(mask(text)).keys(), tomllib.loads(text).keys())
                checked += 1
        self.assertGreater(checked, 5)

