# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §1 п.31 (вердикт 3): универсальный проверяльщик целостности `kernel/integrity.py` — один для модулей и
ядра; хеш ядра считается один раз при старте по перечню `kernel/` и `sync/`, хранится полем `Kernel` и глобальной
`kernel_hash`; среда — кортеж из акта `sys.platform`, поле ядра и глобальная `kernel_local_environment`; таблица
`kernel_table.toml` в корне репозитория совпадает с перечнем ядра; настройка `kernel_integrity_check`: расхождение
с таблицей — отказ сборки; таблицы нет / проверка выключена — INFO, хеш считается всё равно."""
import os

from kernel.acts import names as act_names
from kernel.integrity import KERNEL_FOLDERS, IntegrityChecker, KernelIntegrityError, digest, listing_of_kernel
from kernel.kernel import Kernel
from kernel.launch_config import LaunchConfiguration
from kernel.lib import module_hash
from kernel.notifications import SEVERITY_INFO
from tests._support import world
from tests.base import ROOT
from tests.contract.kernel.modules_manager._support import ModulesContractCase, set_dir
from tests.contract.kernel.kernel_lock_and_context._support import settings
from tools import kernel_table as table_tool
from tools import module_hash as hash_tool

TABLE = os.path.join(ROOT, 'kernel_table.toml')
MODULE_FOLDER = os.path.join(set_dir('integrity'), 'hashed_mod')


class IntegrityCheckerTest(ModulesContractCase):
    def test_checker_lists_a_module_folder_like_the_tool(self):
        kernel = self.make_modules_kernel()
        checker = IntegrityChecker(kernel.acts)
        include, exclude = hash_tool.rule_of(MODULE_FOLDER)
        self.assertEqual(checker.listing(MODULE_FOLDER, include, exclude), hash_tool.compute(MODULE_FOLDER))
        report = checker.check(MODULE_FOLDER, include, exclude, hash_tool.compute(MODULE_FOLDER))
        self.assertTrue(report.ok)
        broken = dict(hash_tool.compute(MODULE_FOLDER))
        broken['main.py'] = '0' * 32
        self.assertEqual(checker.check(MODULE_FOLDER, include, exclude, broken).changed, ('main.py',))

    def test_kernel_listing_covers_kernel_and_sync_and_matches_the_tool(self):
        kernel = self.make_modules_kernel()
        listing = listing_of_kernel(IntegrityChecker(kernel.acts), ROOT)
        self.assertEqual(KERNEL_FOLDERS, ('kernel', 'sync'))
        self.assertIn('kernel/kernel.py', listing)
        self.assertIn('sync/base.py', listing)
        self.assertIn('kernel/integrity.py', listing)
        self.assertNotIn('kernel/lib/__pycache__', ' '.join(listing))
        self.assertTrue(all(not key.startswith('tests') for key in listing))
        self.assertEqual(listing, table_tool.compute(ROOT), 'две дороги — один перечень')
        self.assertEqual(digest(listing), kernel.code_hash)
        self.assertEqual(len(kernel.code_hash), 32)
        self.assertNotEqual(digest(dict(listing, extra='0' * 32)), kernel.code_hash)

    def test_table_in_the_repository_matches_the_code(self):
        # Режим сравнения генератора (ТЗ 1.15ж, пакет 5.5; T-02.8): таблица на диске сверяется с той, что код породил бы
        # сейчас, — и по перечню (`check`), и по тексту файла целиком (шапка с хешем ядра тоже). Раннер перегенерирует
        # таблицу до discovery, поэтому устаревший файл виден при одиночном запуске и в разности рабочего дерева после
        # раннера; независимая от генератора сверка — внутренняя согласованность файла (хеш в шапке — дайджест перечня).
        table = world.read_toml(TABLE)
        self.assertTrue(table_tool.check(ROOT), 'kernel_table.toml отстал от кода: python tools/update_registries.py')
        self.assertEqual(world.read_bytes(TABLE).decode('utf-8'), table_tool.render(table_tool.compute(ROOT)))
        self.assertEqual(table['kernel_hash'], digest(table['files']), 'хеш ядра в шапке — дайджест перечня файла')
        self.assertIn(module_hash.RULE_KEY, table['files'])

    def test_environment_comes_from_the_platform_act(self):
        kernel = self.make_modules_kernel()
        info = kernel.acts.kernel_get_act_atomic(act_names.PLATFORM_ACT_NAME).run().value
        self.assertEqual(kernel.environment, tuple(info))
        self.assertIs(type(kernel.environment), tuple)
        self.assertEqual(len(kernel.environment), 4)
        self.assertEqual(kernel.globals.kernel_global_get_atomic('kernel_hash'), kernel.code_hash)
        self.assertEqual(kernel.globals.kernel_global_get_atomic('kernel_local_environment'), kernel.environment)

    def test_the_launch_folder_is_a_kernel_global(self):
        """Решение владельца 09.11 (письмо сессии ролей): папка, откуда запущена система, — та, где лежат `kernel/`,
        `modules/`, `docs_ru/`; ставит ядро при старте, читают права (`{{global.kernel_local_launch_dir}}`)."""
        from kernel.launch_config import system_root
        kernel = self.make_modules_kernel()
        value = kernel.globals.kernel_global_get_atomic('kernel_local_launch_dir')
        self.assertEqual(value, system_root())
        self.assertTrue(os.path.isabs(value))
        self.assertTrue(os.path.isdir(os.path.join(value, 'kernel')))

    def test_module_hashes_for_the_frame_header(self):
        kernel = self.make_modules_kernel()
        listing = hash_tool.compute(MODULE_FOLDER)
        self.load(kernel, 'integrity', {'hashed_mod': {'files': listing}})
        hashes = kernel.modules.kernel_get_module_hashes_atomic()
        self.assertEqual(hashes, {'hashed_mod': digest(listing), 'plain_mod': None})


class KernelTableCheckTest(ModulesContractCase):
    def _kernel(self, table, **overrides):
        kernel = Kernel(settings=settings(**overrides), kernel_table=table)
        self.addCleanup(lambda: kernel.shutdown() if kernel.is_alive() else None)
        return kernel

    def test_matching_table_is_silent_and_a_changed_file_refuses_to_build(self):
        listing = table_tool.compute(ROOT)
        kernel = self._kernel({'files': listing})
        self.assertEqual(self.notifications(kernel, 'kernel.integrity_unchecked'), ())
        self.assertEqual(self.notifications(kernel, 'kernel.integrity_disabled'), ())
        kernel.shutdown()
        broken = dict(listing)
        broken['kernel/kernel.py'] = '0' * 32
        with self.assertRaises(KernelIntegrityError) as caught:
            self._kernel({'files': broken})
        self.assertIn('kernel/kernel.py', str(caught.exception))
        self.assertIsNone(Kernel._alive_kernel, 'несобранное ядро освободило место в процессе')

    def test_missing_table_and_disabled_check_are_info_only(self):
        kernel = self._kernel(None)
        self.assertEqual(len(self.notifications(kernel, 'kernel.integrity_unchecked', SEVERITY_INFO)), 1)
        self.assertEqual(len(kernel.code_hash), 32, 'хеш считается всё равно')
        kernel.shutdown()
        broken = dict(table_tool.compute(ROOT))
        broken['kernel/kernel.py'] = '0' * 32
        kernel = self._kernel({'files': broken}, kernel_integrity_check=False)
        self.assertEqual(len(self.notifications(kernel, 'kernel.integrity_disabled', SEVERITY_INFO)), 1)
        self.assertEqual(len(kernel.code_hash), 32)
        self.assert_no_warnings(kernel, allowed=('blocks.swap_disabled',))

    def test_table_shape_is_checked(self):
        with self.assertRaises(KernelIntegrityError):
            self._kernel({'files': {'kernel/kernel.py': 7}})
        with self.assertRaises(KernelIntegrityError):
            self._kernel({'nope': {}})
        self.assertIsNone(Kernel._alive_kernel)


class LaunchArgumentTest(ModulesContractCase):
    def test_kernel_table_path_is_parsed_and_passed_to_children(self):
        config = LaunchConfiguration.parse(['--kernel_table=/tmp/kernel_table.toml'])
        self.assertEqual(config.kernel_table_path, '/tmp/kernel_table.toml')
        self.assertIn('--kernel_table=/tmp/kernel_table.toml',
                      config.child_arguments(globals_segment=None, kernel_language=None))
        self.assertIsNone(LaunchConfiguration.parse([]).kernel_table_path)
