# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.13 §4 п.2: целостность — перечень файлов по правилу включения (§1 п.4), табель (§1 п.5), реакция по оси
критичности (§1 п.11); инструмент `tools/module_hash.py` и ядро считают один перечень."""
import os

from kernel.lib import module_hash
from kernel.modules import STATE_FAILED, ModuleLoadError
from kernel.notifications import SEVERITY_ERROR
from tests.contract.kernel.modules_manager._support import ModulesContractCase, set_dir
from tools import module_hash as tool

FOLDER = os.path.join(set_dir('integrity'), 'hashed_mod')


class IntegrityTest(ModulesContractCase):
    def test_tool_listing_follows_the_inclusion_rule(self):
        listing = tool.compute(FOLDER)
        self.assertIn(module_hash.RULE_KEY, listing, 'правило включения — часть перечня')
        self.assertIn('main.py', listing)
        self.assertIn('lib/helper.py', listing)
        self.assertIn('lib/__init__.py', listing)
        self.assertIn('data/blob.bin', listing, 'hash_include модуля включает')
        self.assertIn('.roles/demo.toml', listing, 'служебные субкаталоги — поведение, считаются')
        self.assertIn('settings.toml', listing, 'умолчания поставки — в хеше (ТЗ TZ_kernel_settings_storage_and_timers §3.7)')
        self.assertNotIn('cache/scratch.txt', listing, 'hash_exclude модуля исключает')
        self.assertNotIn('notes.tmp', listing, '*.tmp исключён всегда')
        self.assertTrue(all(len(value) == 32 for key, value in listing.items() if key != module_hash.RULE_KEY))

    def test_lib_selection_is_deterministic_and_excludes_caches(self):
        entries = ('b.py', 'a.py', '__pycache__/a.cpython-313.pyc', 'x.pyc', 'tests/test_x.py', 'Data/B.txt',
                   'lib/.DS_Store', 'settings.toml', 'bin/x.so')
        chosen = module_hash.select(entries, (), ())
        self.assertEqual(chosen, ('a.py', 'b.py', 'bin/x.so', 'Data/B.txt', 'settings.toml'),
                         'порядок — по casefold пути (060)')
        self.assertEqual(module_hash.select(entries, ('*.pyc',), ('*.so',)),
                         ('a.py', 'b.py', 'Data/B.txt', 'settings.toml', 'x.pyc'))
        self.assertNotEqual(module_hash.rule_digest((), ()), module_hash.rule_digest(('*.bin',), ()))

    def test_matching_listing_loads_and_hashed_is_visible(self):
        kernel = self.make_modules_kernel()
        table = {'hashed_mod': {'critical': False, 'files': tool.compute(FOLDER)}}
        report = self.load(kernel, 'integrity', table)
        self.assertEqual(report.loaded, ('hashed_mod', 'plain_mod'))
        self.assertTrue(self.info(kernel, 'hashed_mod').hashed)
        self.assertFalse(self.info(kernel, 'plain_mod').hashed)
        self.assert_no_warnings(kernel)

    def test_changed_file_fails_noncritical_with_a_report(self):
        kernel = self.make_modules_kernel()
        listing = tool.compute(FOLDER)
        listing['lib/helper.py'] = '0' * 32
        report = self.load(kernel, 'integrity', {'hashed_mod': {'files': listing}})
        self.assertEqual(report.loaded, ('plain_mod',))
        self.assertEqual(self.info(kernel, 'hashed_mod').state, STATE_FAILED)
        failed = self.notifications(kernel, 'modules.integrity_failed', SEVERITY_ERROR)
        self.assertEqual(len(failed), 1)
        self.assertIn('lib/helper.py', str(failed[0].payload))

    def test_missing_and_extra_files_are_named(self):
        kernel = self.make_modules_kernel()
        listing = tool.compute(FOLDER)
        listing['lib/gone.py'] = 'f' * 32
        del listing['main.py']
        self.load(kernel, 'integrity', {'hashed_mod': {'files': listing}})
        text = str(self.notifications(kernel, 'modules.integrity_failed', SEVERITY_ERROR)[0].payload)
        self.assertIn('lib/gone.py', text, 'пропавший')
        self.assertIn('main.py', text, 'лишний (под правилом, но вне перечня)')

    def test_rule_change_breaks_the_listing(self):
        kernel = self.make_modules_kernel()
        listing = tool.compute(FOLDER)
        listing[module_hash.RULE_KEY] = module_hash.rule_digest((), ())
        self.load(kernel, 'integrity', {'hashed_mod': {'files': listing}})
        self.assertEqual(self.info(kernel, 'hashed_mod').state, STATE_FAILED)

    def test_critical_mismatch_is_fatal(self):
        kernel = self.make_modules_kernel()
        listing = tool.compute(FOLDER)
        listing['main.py'] = '0' * 32
        with self.assertRaises(ModuleLoadError) as caught:
            self.load(kernel, 'integrity', {'hashed_mod': {'critical': True, 'files': listing}})
        self.assertIn('main.py', str(caught.exception))

    def test_critical_with_matching_listing_loads(self):
        kernel = self.make_modules_kernel()
        report = self.load(kernel, 'integrity', {'hashed_mod': {'critical': True, 'files': tool.compute(FOLDER)}})
        self.assertIn('hashed_mod', report.loaded)
        self.assertTrue(self.info(kernel, 'hashed_mod').critical)

    def test_bad_table_is_rejected_by_the_validator(self):
        kernel = self.make_modules_kernel()
        with self.assertRaises(ModuleLoadError):
            self.load(kernel, 'integrity', {'hashed_mod': {'critical': 'yes'}})


class NewlinesTest(ModulesContractCase):
    """Канон v26.125: модуль, выписанный git на Windows с `\\r\\n`, сходится с табелем, посчитанным по `\\n` (запуск
    27.10: «изменены» были все текстовые файлы всех модулей); бинарь, у которого `\\n` стал `\\r\\n`, — изменён."""

    def _copy_with_crlf(self, *, binary):
        from tests._support import world
        root = self.tmp_dir('integrity-crlf-')
        for directory, _dirs, files in world.walk(set_dir('integrity')):
            rel = os.path.relpath(directory, set_dir('integrity'))
            if '__pycache__' in rel.split(os.sep):
                continue
            target = os.path.join(root, rel)
            world.makedirs(target, exist_ok=True)
            for name in files:
                data = world.read_bytes(os.path.join(directory, name))
                if not name.endswith('.bin') or binary:
                    data = data.replace(b'\n', b'\r\n')
                world.write_bytes(os.path.join(target, name), data)
        return root

    def test_text_with_crlf_matches_the_lf_listing(self):
        kernel = self.make_modules_kernel()
        root = self._copy_with_crlf(binary=False)
        self.assertEqual(tool.compute(os.path.join(root, 'hashed_mod')), tool.compute(FOLDER),
                         'инструмент табеля: тот же перечень при \\r\\n в текстах')
        # Загрузка самой копии в общем процессе тестов может не состояться (пакет модуля — один на процесс); здесь
        # важна сверка — она идёт до импорта.
        kernel.modules.kernel_load_modules_non_atomic(root, {'hashed_mod': {'files': tool.compute(FOLDER)}})
        self.assertEqual(self.notifications(kernel, 'modules.integrity_failed', SEVERITY_ERROR), ())

    def test_binary_with_crlf_is_changed(self):
        kernel = self.make_modules_kernel()
        root = self._copy_with_crlf(binary=True)
        kernel.modules.kernel_load_modules_non_atomic(root, {'hashed_mod': {'files': tool.compute(FOLDER)}})
        failed = self.notifications(kernel, 'modules.integrity_failed', SEVERITY_ERROR)
        self.assertEqual(len(failed), 1)
        text = str(failed[0].payload)
        self.assertIn('data/blob.bin', text)
        self.assertNotIn('main.py', text, 'текст с \\r\\n не изменён')
