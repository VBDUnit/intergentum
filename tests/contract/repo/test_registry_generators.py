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
