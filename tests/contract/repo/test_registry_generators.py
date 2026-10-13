# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Генераторы реестров дают один и тот же результат на чистом и грязном дереве (второе ревью, R-10) и знают все
готовые механизмы, которые навыки велят брать готовыми (R-11)."""
import os
import tempfile

from tests.base import ROOT, FmaosTestCase
from tools.registries import libs, mechanisms


class LibsRegistryTest(FmaosTestCase):
    def test_cache_folders_are_not_libs(self):
        root = tempfile.mkdtemp(prefix='fmaos-libs-')
        self.addCleanup(lambda: __import__('shutil').rmtree(root, ignore_errors=True))
        os.makedirs(os.path.join(root, 'kernel', 'lib', '__pycache__'))
        os.makedirs(os.path.join(root, 'kernel', 'lib', 'foo'))
        os.makedirs(os.path.join(root, 'kernel', 'lib', 'bar'))
        with open(os.path.join(root, 'kernel', 'lib', 'foo', 'LIB.toml'), 'w', encoding='utf-8') as f:
            f.write('name = "foo"\nversion = "1.2"\nsource_repo = "r"\nstatus = "ok"\n')
        with open(os.path.join(root, 'kernel', 'lib', '__pycache__', 'x.pyc'), 'wb') as f:
            f.write(b'\x00')
        out = libs.update(root)
        with open(out, encoding='utf-8') as f:
            text = f.read()
        self.assertIn('| foo | kernel | 1.2 |', text)
        self.assertIn('| bar | kernel |', text, 'либа без паспорта видна с пометкой — это нарушение, не мусор')
        self.assertNotIn('__pycache__', text)

    def test_committed_registry_has_no_cache_rows(self):
        with open(os.path.join(ROOT, 'docs_ru', 'dev', 'registries', 'LIBS.md'), encoding='utf-8') as f:
            self.assertNotIn('__pycache__', f.read())


class MechanismsRegistryTest(FmaosTestCase):
    def test_registry_scaffold_is_a_known_mechanism(self):
        out = mechanisms.update(ROOT)
        with open(out, encoding='utf-8') as f:
            text = f.read()
        for name in ('EntityRegistry', 'emit_registry_before', 'emit_registry_after', 'identity_of',
                     'schedule_or_defer_kernel_task', 'pick_text', 'values_equal'):
            self.assertIn(f'`{name}`', text, name)

    def test_sections_come_from_marks_in_the_code(self):
        """ТЗ 1.15ж, пакет 4.9 (X-16, R-11): секции реестра собираются по пометке `#: MECHANISM: <секция>` в файле, не по
        ручному списку генератора; новая дверь попадает в реестр вместе с пометкой своего файла."""
        root = tempfile.mkdtemp(prefix='mechanisms-')
        self.addCleanup(lambda: __import__('shutil').rmtree(root, ignore_errors=True))
        os.makedirs(os.path.join(root, 'kernel', 'lib'))
        os.makedirs(os.path.join(root, 'sync'))
        with open(os.path.join(root, 'sync', '__init__.py'), 'w', encoding='utf-8') as f:
            f.write('__all__ = []\n')
        with open(os.path.join(root, 'kernel', 'door.py'), 'w', encoding='utf-8') as f:
            f.write('"""Дверь."""\n#: MECHANISM: Время и процесс\n\n\ndef tick_1992():\n    """Тик."""\n')
        with open(os.path.join(root, 'kernel', 'plain.py'), 'w', encoding='utf-8') as f:
            f.write('def not_a_mechanism():\n    """Без пометки."""\n')
        import sys
        saved = sys.modules.pop('sync', None)
        self.addCleanup(lambda: sys.modules.__setitem__('sync', saved) if saved is not None else None)
        out = mechanisms.update(root)
        with open(out, encoding='utf-8') as f:
            text = f.read()
        self.assertIn('## Время и процесс', text)
        self.assertIn('| `tick_1992` | `kernel/door.py` | Тик. |', text)
        self.assertNotIn('not_a_mechanism', text)

    def test_doors_named_by_the_skills_are_registered(self):
        out = mechanisms.update(ROOT)
        with open(out, encoding='utf-8') as f:
            text = f.read()
        for name, rel in (('monotonic', 'kernel/system_acts.py'), ('KernelSubsystem', 'kernel/subsystem.py'),
                          ('unrestricted_acts_scope', 'kernel/acts/scope.py'), ('Mailbox', 'sync/mailbox.py')):
            self.assertIn(f'| `{name}` | `{rel}` |', text, name)
        self.assertNotIn('| `Mailbox` | `sync/mailbox.py` | — |', text, 'у механизма есть описание')
