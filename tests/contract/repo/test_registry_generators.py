# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Генераторы реестров дают один и тот же результат на чистом и грязном дереве (второе ревью, R-10) и знают все
готовые механизмы, которые навыки велят брать готовыми (R-11)."""
import os

from tests._support import world
from tests.base import ROOT, FmaosTestCase
from tools.registries import libs, mechanisms


class LibsRegistryTest(FmaosTestCase):
    def test_cache_folders_are_not_libs(self):
        root = world.make_temp_dir(prefix='fmaos-libs-')
        self.addCleanup(lambda: __import__('shutil').rmtree(root, ignore_errors=True))
        world.makedirs(os.path.join(root, 'kernel', 'lib', '__pycache__'))
        world.makedirs(os.path.join(root, 'kernel', 'lib', 'foo'))
        world.makedirs(os.path.join(root, 'kernel', 'lib', 'bar'))
        world.write_text(os.path.join(root, 'kernel', 'lib', 'foo', 'LIB.toml'), 'name = "foo"\nversion = "1.2"\nsource_repo = "r"\nstatus = "ok"\n')
        world.write_bytes(os.path.join(root, 'kernel', 'lib', '__pycache__', 'x.pyc'), b'\x00')
        out = libs.update(root)
        text = world.read_text(out)
        self.assertIn('| foo | kernel | 1.2 |', text)
        self.assertIn('| bar | kernel |', text, 'либа без паспорта видна с пометкой — это нарушение, не мусор')
        self.assertNotIn('__pycache__', text)

    def test_committed_registry_has_no_cache_rows(self):
        self.assertNotIn('__pycache__', world.read_text(os.path.join(ROOT, 'docs_ru', 'dev', 'registries', 'LIBS.md')))


class MechanismsRegistryTest(FmaosTestCase):
    def test_registry_scaffold_is_a_known_mechanism(self):
        out = mechanisms.update(ROOT)
        text = world.read_text(out)
        for name in ('EntityRegistry', 'emit_registry_before', 'emit_registry_after', 'identity_of',
                     'schedule_or_defer_kernel_task', 'pick_text', 'values_equal'):
            self.assertIn(f'`{name}`', text, name)

    def test_sections_come_from_marks_in_the_code(self):
        """ТЗ 1.15ж, пакет 4.9 (X-16, R-11): секции реестра собираются по пометке `#: MECHANISM: <секция>` в файле, не по
        ручному списку генератора; новая дверь попадает в реестр вместе с пометкой своего файла."""
        root = world.make_temp_dir(prefix='mechanisms-')
        self.addCleanup(lambda: __import__('shutil').rmtree(root, ignore_errors=True))
        world.makedirs(os.path.join(root, 'kernel', 'lib'))
        world.makedirs(os.path.join(root, 'sync'))
        world.write_text(os.path.join(root, 'sync', '__init__.py'), '__all__ = []\n')
        world.write_text(os.path.join(root, 'kernel', 'door.py'), '"""Дверь."""\n#: MECHANISM: Время и процесс\n\n\ndef tick_1992():\n    """Тик."""\n')
        world.write_text(os.path.join(root, 'kernel', 'plain.py'), 'def not_a_mechanism():\n    """Без пометки."""\n')
        import sys
        saved = sys.modules.pop('sync', None)
        self.addCleanup(lambda: sys.modules.__setitem__('sync', saved) if saved is not None else None)
        out = mechanisms.update(root)
        text = world.read_text(out)
        self.assertIn('## Время и процесс', text)
        self.assertIn('| `tick_1992` | `kernel/door.py` | Тик. |', text)
        self.assertNotIn('not_a_mechanism', text)

    def test_doors_named_by_the_skills_are_registered(self):
        out = mechanisms.update(ROOT)
        text = world.read_text(out)
        for name, rel in (('monotonic', 'kernel/system_acts.py'), ('KernelSubsystem', 'kernel/subsystem.py'),
                          ('unrestricted_acts_scope', 'kernel/acts/scope.py'), ('Mailbox', 'sync/mailbox.py')):
            self.assertIn(f'| `{name}` | `{rel}` |', text, name)
        self.assertNotIn('| `Mailbox` | `sync/mailbox.py` | — |', text, 'у механизма есть описание')


class CheckModeTest(FmaosTestCase):
    """Режим сравнения генераторов (ТЗ 1.15ж, пакет 5.5; T-02.7–8): сверка файла с кодом не пишет на диск и видит
    устаревший файл. Проверяется на временном дереве с известным кодом — раннер перегенерирует реестры репозитория до
    discovery, и сверка репозитория в полном прогоне не умеет показать устаревший файл сама."""

    def _tree(self):
        root = world.make_temp_dir(prefix='registry-check-')
        self.addCleanup(lambda: __import__('shutil').rmtree(root, ignore_errors=True))
        world.makedirs(os.path.join(root, 'kernel'))
        world.makedirs(os.path.join(root, 'sync'))
        world.write_text(os.path.join(root, 'kernel', 'one.py'), 'VALUE = 1992\n')
        world.write_text(os.path.join(root, 'sync', 'two.py'), 'VALUE = 905\n')
        return root

    def test_kernel_table_check_sees_a_stale_file_and_does_not_write(self):
        from tools import kernel_table
        root = self._tree()
        self.assertFalse(kernel_table.check(root), 'таблицы нет — расхождение')
        self.assertFalse(world.exists(kernel_table.table_path(root)), 'сверка не создала файл')
        kernel_table.update(root)
        self.assertTrue(kernel_table.check(root))
        stale = world.read_text(kernel_table.table_path(root))
        world.write_text(os.path.join(root, 'kernel', 'one.py'), 'VALUE = 1993\n')
        self.assertFalse(kernel_table.check(root), 'код изменился, таблица осталась старой — сверка это видит')
        self.assertEqual(world.read_text(kernel_table.table_path(root)), stale, 'сверка файл не переписала')
        kernel_table.update(root)
        self.assertTrue(kernel_table.check(root))

    def test_modules_table_recomputes_listed_modules_and_keeps_criticality(self):
        from tools import modules_table
        root = world.make_temp_dir(prefix='registry-modules-table-')
        self.addCleanup(lambda: __import__('shutil').rmtree(root, ignore_errors=True))
        self.assertTrue(modules_table.check(root), 'табеля нет — сверять нечего')
        modules_table.update(root)
        self.assertFalse(world.exists(modules_table.table_path(root)), 'пустой табель не создаётся: критичность — решение архитектора')
        world.makedirs(os.path.join(root, 'modules', 'alpha'))
        world.makedirs(os.path.join(root, 'modules', 'beta'))
        world.write_text(os.path.join(root, 'modules', 'alpha', 'main.py'), 'VALUE = 1992\n')
        world.write_text(os.path.join(root, 'modules', 'beta', 'main.py'), 'VALUE = 905\n')
        world.write_text(modules_table.table_path(root), '[alpha]\ncritical = true\n\n[beta]\ncritical = false\n'
                         '[beta.files]\n"main.py" = "stale"\n')
        self.assertFalse(modules_table.check(root), 'перечень beta устарел, у alpha его нет')
        modules_table.update(root)
        self.assertTrue(modules_table.check(root))
        table = modules_table.read(root)
        self.assertEqual((table['alpha']['critical'], table['beta']['critical']), (True, False), 'критичность не тронута')
        self.assertIn('main.py', table['alpha']['files'])
        self.assertNotEqual(table['beta']['files']['main.py'], 'stale')
        self.assertNotIn('gamma', table, 'модуль вне табеля не добавляется')
        world.write_text(os.path.join(root, 'modules', 'alpha', 'main.py'), 'VALUE = 1993\n')
        self.assertFalse(modules_table.check(root), 'код модуля изменился — сверка видит')
        modules_table.update(root)
        self.assertTrue(modules_table.check(root))

    def test_snapshot_records_check_sees_a_stale_file_and_does_not_write(self):
        from tools.registries import snapshot_records
        root = world.make_temp_dir(prefix='registry-records-')
        self.addCleanup(lambda: __import__('shutil').rmtree(root, ignore_errors=True))
        path = os.path.join(root, 'SNAPSHOT_RECORDS.md')
        fresh = snapshot_records.render((('FEED', 0x0101, 'I', 'поколение'),), 1, 1)
        self.assertIn('| `FEED` | 0x0101 | I | поколение |', fresh)
        self.assertFalse(snapshot_records.is_current(path, fresh), 'файла нет — расхождение')
        world.write_text(path, fresh)
        self.assertTrue(snapshot_records.is_current(path, fresh))
        newer = snapshot_records.render((('FEED', 0x0101, 'I', 'поколение'), ('FACT', 0x0204, 'I, P', 'имя')), 1, 1)
        self.assertFalse(snapshot_records.is_current(path, newer), 'запись добавлена в код, реестр остался прежним')
        self.assertEqual(world.read_text(path), fresh, 'сверка файл не переписала')

    def test_repository_registries_pass_the_check_mode(self):
        from tools import kernel_table
        from tools.registries import snapshot_records
        self.assertTrue(kernel_table.check(ROOT))
        self.assertTrue(snapshot_records.check(ROOT))
