# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Проверка файлов `.inference_politics` всех модулей репозитория (просьба владельца 28.10: кривая политика бьёт по
голове при каждом прогоне тестов, а не всплывает письмами соседей).

Набор стенда — копии модуля инференса и каждого модуля репозитория, у которого есть папка `.inference_politics` (новый
модуль попадает под проверку сам). Каждый файл разбирается тем же разборщиком, что у инференса
(`modules/inference/conversion/rules.py`), на настоящем ядре с загруженными модулями — значит, утверждения условий
сверяются с реестром (`image.is_raster` и родня), а эффекторы `convert_direct` — с зарегистрированными. Файл не `.toml`
в папке инференс молча пропускает — здесь это тоже ошибка.

Чинит файл сессия модуля-владельца: формат — навык `content-modules` («Политика инференса»), образец —
`modules/images/.inference_politics/images.toml`.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile
import tomllib
from types import SimpleNamespace

from kernel.entities.chunks import TextChunk
from tests.base import ROOT
from tests._support.module_packages import load_modules
from tests._support.waiting import within
from tests.stand.inference import _support
from tests.stand.inference._support import InferenceStandCase, MODULE, settings_text

FOLDER = '.inference_politics'
SUFFIX = '.toml'
MODULES_DIR = os.path.join(ROOT, 'modules')
_SET = []


def owners():
    """Модули репозитория с папкой `.inference_politics`, по имени."""
    return sorted(name for name in os.listdir(MODULES_DIR)
                  if os.path.isdir(os.path.join(MODULES_DIR, name, FOLDER)) and name != MODULE)


def files_set():
    """Набор: копии инференса и модулей-владельцев политик — одна на процесс тестов."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-inference-politics-files-')
        atexit.register(shutil.rmtree, folder, True)
        ignore = shutil.ignore_patterns('__pycache__', 'tests')
        for name in (MODULE,) + tuple(owners()):
            shutil.copytree(os.path.join(MODULES_DIR, name), os.path.join(folder, name), ignore=ignore)
        _SET.append(folder)
    return _SET[0]


class PoliticsFilesTest(InferenceStandCase):
    def load_modules(self):
        self.addAsyncCleanup(self._shutdown_pool)
        load_modules(self.kernel, files_set(), {name: {'critical': True} for name in (MODULE,) + tuple(owners())})

    async def _shutdown_pool(self):
        await within(self.kernel.multimodal.shutdown_pool_async(emergency=True))

    @staticmethod
    def write_settings(script=(), **kwargs):
        with open(os.path.join(files_set(), MODULE, 'settings.toml'), 'w', encoding='utf-8') as stream:
            stream.write(settings_text(script, **kwargs))

    def problems(self, module):
        rules = importlib.import_module(f'modules.{MODULE}.conversion.rules')
        ctx = importlib.import_module(f'modules.{MODULE}.state').CTX
        folder = os.path.join(MODULES_DIR, module, FOLDER)
        found = []
        for name in sorted(os.listdir(folder)):
            where = f'modules/{module}/{FOLDER}/{name}'
            path = os.path.join(folder, name)
            if not os.path.isfile(path) or not name.endswith(SUFFIX):
                found.append(f'{where}: не файл {SUFFIX} — инференс его пропустит молча')
                continue
            try:
                with open(path, 'rb') as stream:
                    parsed = rules.parse_addition(ctx, tomllib.loads(stream.read().decode('utf-8')), f'{module}:{name}')
            except ValueError as error:                  # UnicodeDecodeError, TOMLDecodeError, RuleError
                found.append(f'{where}: {error}')
                continue
            for rule in parsed:
                if rule.kind == rules.CONVERT_DIRECT and ctx.kernel_get_effector_atomic(rule.effector) is None:
                    found.append(f'{where}: правило №{rule.index} — эффектора «{rule.effector}» нет в реестре')
        return found

    async def test_every_module_politics_file_is_valid(self):
        self.assertTrue(owners(), 'в репозитории есть модули с политикой инференса')
        for module in owners():
            with self.subTest(module=module):
                found = self.problems(module)
                self.assertEqual(found, [], f'политика инференса модуля «{module}» не принимается инференсом — '
                                            f'чинит сессия модуля (формат: навык content-modules):\n' +
                                            '\n'.join(found))

    async def test_scene_revisions_keep_the_name_and_explicit_frame(self):
        prepare = importlib.import_module(f'modules.{MODULE}.conversion.prepare')
        knowledge = importlib.import_module(f'modules.{MODULE}.providers.knowledge')
        ctx = importlib.import_module(f'modules.{MODULE}.state').CTX
        m3d = importlib.import_module('modules.graphics3d.lib.micro3d')
        masks = importlib.import_module('modules.graphics3d.lib.micro3d_masks')
        scene = m3d.Scene()
        scene.add_box(name='body', parent=masks.container(scene))
        original = self.acts.kernel_create_binary_chunk_from_bytes_atomic(m3d.encode_m3d(scene), type_hint='model/x-m3d',
                                                                          extension='m3d')
        effectors = self.kernel.multimodal
        apply = effectors.kernel_get_effector_atomic('processor_model_apply')
        revision = await apply.invoke_async(original, {'steps': [{'op': 'create', 'type': 'EMPTY', 'name': 'anchor'}]})
        render = effectors.kernel_get_effector_atomic('converter_model_render')
        preview = await render.invoke_async(revision, {'views': 'front', 'width': 64, 'height': 64, 'hardware': False})
        report = TextChunk('Created anchor')
        messages = (SimpleNamespace(chunks=(original,)), SimpleNamespace(chunks=(report, revision)),
                    SimpleNamespace(chunks=(preview,)))
        provider = SimpleNamespace(name='test', family='OPENAI_CHAT')
        model = knowledge.ModelInfo(name='seeing', context_window=8192, max_output=1024,
                                    tools_placement='native', continuation_style='none',
                                    modalities=('text', 'image'))
        with _support.as_module(MODULE):
            forms = await prepare.prepare_async(ctx, messages, provider, model, 0)
        self.assertEqual(forms[str(original.id)].media_type, 'image/png')
        self.assertEqual(forms[str(preview.id)].media_type, 'image/png')
        result = forms[str(revision.id)]
        self.assertEqual((result.kind, result.text), (prepare.FORM_STUB, revision.visible_name))

    async def test_a_broken_file_is_caught(self):
        """Проверка видит то, что должна: псевдосинтаксис строкой, неизвестное утверждение, лишний файл."""
        rules = importlib.import_module(f'modules.{MODULE}.conversion.rules')
        ctx = importlib.import_module(f'modules.{MODULE}.state').CTX
        for text in ('[[conversion]]\nwhen = "chunk.type == \'image/png\'"\naction = "stub"\n',
                     '[[conversion]]\nwhen = { assert = "no.such_assertion" }\naction = "stub"\n',
                     '[[conversion]]\naction = "convert_direct(encoder_image_png)"\n'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                rules.parse_addition(ctx, tomllib.loads(text), 'probe:bad.toml')
