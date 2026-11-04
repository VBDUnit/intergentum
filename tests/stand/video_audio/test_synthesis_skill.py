# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Навык синтеза звука (`.skills/video-audio-synthesis/`): каждый рецепт справочника вместе с блоками исполняется в
песочнице TyphonHeavy с фасадом pydub — там, где его запустит агент, — пишет WAV и печатает строку `check:`.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import re

from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.stand.typhon_heavy import _support as heavy_support
from tests.stand.typhon_heavy._support import HeavyStandCase
from tests.stand.video_audio.test_doors import VIDEO_AUDIO, module_set

SKILL = os.path.join(ROOT, 'modules', 'video_audio', '.skills', 'video-audio-synthesis')
_BLOCK = re.compile(r'```python\n(.*?)```', re.S)
_RECIPE = re.compile(r'^### (\w+)\n.*?```python\n(.*?)```', re.S | re.M)


def _read(name):
    with open(os.path.join(SKILL, 'references', name), encoding='utf-8') as stream:
        return stream.read()


def blocks():
    found = _BLOCK.findall(_read('blocks.md'))
    assert len(found) == 1, 'в blocks.md ровно один блок кода'
    return found[0]


def recipes():
    return _RECIPE.findall(_read('recipes.md'))


class SynthesisRecipesTest(HeavyStandCase):
    async def asyncSetUp(self):
        await super(HeavyStandCase, self).asyncSetUp()
        self.kernel = self.make_tools_kernel()
        load_modules(self.kernel, module_set(heavy_support.MODULE),
                     {heavy_support.MODULE: {'critical': True}, VIDEO_AUDIO: {'critical': False}})
        self.room_id, self.root = self.room(self.kernel)
        self.module_state = importlib.import_module(f'modules.{heavy_support.MODULE}.state')
        self.work = os.path.realpath(self.tmp_dir())

    async def test_every_recipe_renders_in_the_sandbox(self):
        await self.catalog_ready()
        found = recipes()
        self.assertGreaterEqual(len(found), 10)
        head = blocks()
        for name, code in found:
            with self.subTest(recipe=name):
                script = head + '\n' + code.replace('/mnt/results/', self.work + '/')
                _, answer = await self.call(script=script, packages='Pydub', paths=f'{self.work} rw', seconds=600)
                text = self.text_of(answer)
                self.assertIn('check:', text, text)
                self.assertNotIn('Traceback', text, text)
        written = sorted(os.listdir(self.work))
        self.assertTrue(all(name.endswith('.wav') for name in written), written)
        for name in written:
            with open(os.path.join(self.work, name), 'rb') as stream:
                self.assertEqual(stream.read(4), b'RIFF', name)
