# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Real effector routing: model -> marked RAW -> image fitting -> provider PNG.

Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.
"""
import importlib
import os
import shutil
import struct
import tempfile

from kernel.entities.chunks import TextChunk
from tests.base import ROOT
from tests._support.module_packages import load_modules
from tests._support.waiting import within
from tests.stand.inference._support import InferenceStandCase, settings_text

MODULES = ('inference', 'images', 'graphics3d')
_SET = []


def module_set():
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='graphics3d-inference-overview-')
        atexit.register(shutil.rmtree, folder, True)
        for name in MODULES:
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SET.append(folder)
    return _SET[0]


class OverviewInference(InferenceStandCase):
    SETTINGS_TAIL = '[models."dummy-model"]\nmodalities = ["text", "image"]\nlimits = { image = { max_side = 512 } }\n'

    @staticmethod
    def write_settings(script=(), **kwargs):
        with open(os.path.join(module_set(), 'inference', 'settings.toml'), 'w', encoding='utf-8') as stream:
            stream.write(settings_text(script, **kwargs))

    def load_modules(self):
        self.addAsyncCleanup(self._shutdown_pool)
        load_modules(self.kernel, module_set(), {name: {'critical': True} for name in MODULES})

    async def _shutdown_pool(self):
        await within(self.kernel.multimodal.shutdown_pool_async(emergency=True))

    def model(self):
        m3d = importlib.import_module('modules.graphics3d.lib.micro3d')
        scene = m3d.Scene()
        scene.add_tube(name='washer', radius1=1, radius2=0.5, height=0.3)
        data = m3d.encode_m3d(scene)
        return self.acts.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint='model/x-m3d', extension='m3d')

    async def test_first_look_follows_provider_capabilities(self):
        chunk = self.model()
        agent = self.agent()
        self.add(agent, chunks=(TextChunk('look at'), chunk))
        await self.settle(agent, seconds=120)
        content = self.request()['messages'][-1]['content']
        images = [part for part in content if part['type'] == 'image']
        self.assertEqual(len(images), 1)
        self.assertEqual(images[0]['media_type'], 'image/png')
        data = bytes(images[0]['data'])
        self.assertEqual(data[:8], b'\x89PNG\r\n\x1a\n')
        width, height = struct.unpack('>II', data[16:24])
        self.assertEqual(width, 512)
        self.assertGreater(height, 200)
        self.assertLessEqual(height, 512)
        text = '\n'.join(p.get('text', '') for p in content if p['type'] == 'text')
        self.assertIn(chunk.visible_name, text)
        routes = self.notifications(self.kernel, code='multimodal.lossy_route')
        self.assertTrue(any('converter_model_views' in str(n.payload) for n in routes))
        self.assert_no_warnings(self.kernel, allowed=('multimodal.lossy_route',))

    async def test_sat_attachment_stays_a_file_stub(self):
        m3d = importlib.import_module('modules.graphics3d.lib.micro3d')
        scene = m3d.Scene()
        scene.add_box()
        result = m3d.encode_sat(scene)
        chunk = self.acts.kernel_create_binary_chunk_from_bytes_atomic(
            result.files[result.main], type_hint='model/x-sat', extension='sat')
        estimate = self.kernel.multimodal.kernel_get_chunk_tokens_non_atomic
        self.assertLess(estimate(chunk), estimate(self.model()))
        agent = self.agent()
        self.add(agent, chunks=(TextChunk('keep the exchange file'), chunk))
        await self.settle(agent, seconds=120)
        content = self.request()['messages'][-1]['content']
        if not isinstance(content, str):
            self.assertTrue(all(part['type'] == 'text' for part in content), content)
            content = '\n'.join(part.get('text', '') for part in content)
        self.assertIn(chunk.visible_name, content)
        self.assertNotIn('End-of-ACIS-data', content)
        self.assertFalse(self.notifications(self.kernel, code='multimodal.lossy_route'))


class TextOverviewInference(OverviewInference):
    SETTINGS_TAIL = ''

    async def test_first_look_follows_provider_capabilities(self):
        chunk = self.model()
        agent = self.agent()
        self.add(agent, chunks=(TextChunk('look at'), chunk))
        await self.settle(agent, seconds=120)
        content = self.request()['messages'][-1]['content']
        self.assertIsInstance(content, str)
        self.assertIn('[front]', content)
        self.assertIn('[iso]', content)
        routes = self.notifications(self.kernel, code='multimodal.lossy_route')
        self.assertTrue(any('converter_model_ascii_views' in str(n.payload) for n in routes))
        self.assertFalse(any('converter_model_views;' in str(n.payload) for n in routes))
        self.assert_no_warnings(self.kernel, allowed=('multimodal.lossy_route',))

    async def test_labelled_viewport_reaches_text_model_as_ascii(self):
        viewport = self.kernel.multimodal.kernel_get_effector_atomic('converter_model_render')
        frame = await within(viewport.invoke_async(
            self.model(), {'views': 'sides', 'level': 'SURFACE', 'width': 480, 'height': 480,
                           'markup': True, 'hardware': False}), seconds=60)
        found, manifest = frame.meta.find_visible('graphics3d.manifest')
        self.assertTrue(found and manifest)
        agent = self.agent()
        self.add(agent, chunks=(TextChunk('Inspect this viewport'), frame))
        await self.settle(agent, seconds=120)
        content = self.request()['messages'][-1]['content']
        self.assertIsInstance(content, str)
        self.assertIn('ASCII art', content)
        routes = self.notifications(self.kernel, code='multimodal.lossy_route')
        self.assertTrue(any('converter_image_to_ascii' in str(n.payload) for n in routes))
        self.assert_no_warnings(self.kernel, allowed=('multimodal.lossy_route',))
