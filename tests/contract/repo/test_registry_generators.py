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
