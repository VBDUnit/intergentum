# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд вклада модуля изображений в интерфейс (`.gui`): настоящие модули `gui` и `images` и подставной `net` стенда
gui в одном наборе. Скан gui находит просмотрщик, о модуле и субтитры без предупреждений; реестр просмотрщиков
отдаёт типы картинок с бекендом; бекенд — публичная функция модуля — отвечает через `api` gui (тело чанка окнами).
Фронт-часть просмотрщика (песочная страница) здесь не исполняется — браузера на стенде нет.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile
import unittest
import unittest.mock

from tests.base import ROOT
from tests._support.module_packages import load_modules
from tests.contract.kernel.snapshots._support import SnapshotsAsyncContractCase

GUI = 'gui'
NET = 'net'
IMAGES = 'images'
NET_DIR = os.path.join(ROOT, 'tests', '_dummies', 'gui_stand', NET)
VIEWER = 'images.image_viewer'
_SET = []


def gui_and_images():
    """Папка набора: копии gui (с пустым фронтендом) и images, подставной net — одна на процесс тестов."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-images-gui-')
        atexit.register(shutil.rmtree, folder, True)
        ignore = shutil.ignore_patterns('__pycache__', 'tests')
        for name in (GUI, IMAGES):
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name), ignore=ignore)
        shutil.copytree(NET_DIR, os.path.join(folder, NET), ignore=ignore)
        frontend = os.path.join(folder, GUI, 'frontend')
        os.makedirs(frontend, exist_ok=True)
        with open(os.path.join(frontend, 'index.html'), 'wb') as stream:
            stream.write(b'<!doctype html><title>images gui stand</title>')
        _SET.append(folder)
    return _SET[0]


class ImagesGuiStandCase(SnapshotsAsyncContractCase):
    TABLE = {GUI: {'critical': True}, NET: {'critical': True}, IMAGES: {'critical': True}}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        patcher = unittest.mock.patch('webbrowser.open', return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.kernel = self.make_snapshot_kernel()
        self.addAsyncCleanup(self._shutdown_pool)
        load_modules(self.kernel, gui_and_images(), self.TABLE)
        self.gui = importlib.import_module('modules.gui.state')
        self.assertTrue(await self.wait_for(lambda: self.gui.CONTRIBUTIONS is not None), 'скан .gui не прошёл')
        self.lib = importlib.import_module(f'modules.{IMAGES}.lib.microimg')

    async def _shutdown_pool(self):
        await self.kernel.multimodal.shutdown_pool_async(emergency=True)


class ViewerTest(ImagesGuiStandCase):
    async def test_preview_metrics_reads_long_jpeg_header_within_budget(self):
        public = importlib.import_module('modules.images.public.viewer')
        viewer_api = importlib.import_module('modules.gui.server.viewers').ViewerApi
        frame = self.lib.make_frame(6, 4, 'bgra8', bytes((10, 20, 30, 255)) * 24)
        jpeg = self.lib.encode_jpeg(frame, quality=80)
        padding = bytes(6000)
        data = jpeg[:2] + b'\xff\xe1' + (len(padding) + 2).to_bytes(2, 'big') + padding + jpeg[2:]
        chunk = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint='image/jpeg')
        _kind, metrics = await public.render_image_view(str(chunk.id), 'preview_info', {},
            viewer_api(chunk, preview_limit=10000, preview_memory=100000))
        self.assertEqual((metrics['width_px'], metrics['height_px'], metrics['decoded_bytes']), (6, 4, 96))

    async def test_raw_from_another_producer_is_inline_and_transmitted_as_png(self):
        from kernel.entities.meta import AREA_SEMILOCAL
        from tests._support.frames import as_module
        chunk = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
            bytes((10, 20, 30, 255)) * 24, type_hint='image/bgra8', extension='raw')
        with as_module('graphics3d'):
            chunk.meta.set(AREA_SEMILOCAL, 'images.raw',
                           {'width_px': 6, 'height_px': 4, 'pixel_format': 'bgra8'})
            chunk.meta.set(AREA_SEMILOCAL, 'images.frame_bounds', [[0, -1]])
        api = importlib.import_module('modules.gui.server.viewers').ViewerApi(chunk)
        public = importlib.import_module('modules.images.public.viewer')
        kind, data = await public.render_image_view(str(chunk.id), 'png', {}, api)
        self.assertEqual(kind, 'image/png')
        frame = self.lib.decode(data).frames[0]
        self.assertEqual((frame.meta.width, frame.meta.height), (6, 4))
        self.assertEqual(frame.data, bytes((10, 20, 30, 255)) * 24)
        registry = importlib.import_module('modules.gui.public.viewers').registry_value()
        self.assertTrue(registry['image_bgra8']['inline'])

    async def test_foreign_raw_sixteen_bit_png_preserves_samples(self):
        from kernel.entities.meta import AREA_SEMILOCAL
        from tests._support.frames import as_module
        pixels = bytes((1, 2, 3, 4, 5, 6, 255, 255)) * 6
        chunk = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
            pixels, type_hint='image/bgra16', extension='raw')
        with as_module('graphics3d'):
            chunk.meta.set(AREA_SEMILOCAL, 'images.raw',
                           {'width_px': 3, 'height_px': 2, 'pixel_format': 'bgra16'})
        api = importlib.import_module('modules.gui.server.viewers').ViewerApi(chunk)
        public = importlib.import_module('modules.images.public.viewer')
        kind, data = await public.render_image_view(str(chunk.id), 'png', {}, api)
        self.assertEqual(kind, 'image/png')
        frame = self.lib.decode(data).frames[0]
        self.assertEqual(frame.meta.pixel_format, 'bgra16')
        self.assertEqual(frame.data, pixels)

    @staticmethod
    def tga(width, height, bgr):
        """Несжатый TGA 24 бита снизу вверх — руками: кодировщика tga у библиотеки нет."""
        header = bytes((0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, width & 255, width >> 8, height & 255, height >> 8, 24, 0))
        return header + bytes(bgr) * (width * height)

    async def test_scan_takes_viewer_about_and_subtitles(self):
        for code in ('gui.viewer_manifest_invalid', 'gui.gui_file_invalid'):
            found = [n for n in self.notifications(self.kernel, code) if n.payload.get('module') == IMAGES]
            self.assertEqual(found, [], code)
        viewers = importlib.import_module('modules.gui.public.viewers')
        registry = viewers.registry_value()
        for content_type in ('image/png', 'image/svg+xml', 'image/emf', 'image/tga', 'image/x-icon', 'image/bgra8',
                             'image/gray16'):
            entry = registry.get(importlib.import_module('modules.images.state').CTX
                                 .kernel_normalize_type_hint_atomic(content_type))
            self.assertIsNotNone(entry, content_type)
            self.assertEqual(entry['viewer'], VIEWER)
            self.assertTrue(entry['interactive'] and entry['wants_wheel'] and entry['backend'])
            self.assertEqual(entry['view']['zoom_step'], 1.15, '[options.view] — кадру как есть (gui v26.114)')
            self.assertEqual((entry['view']['grid_from'], entry['view']['grid_full']), (10, 20))
        contributions = self.gui.CONTRIBUTIONS
        self.assertIn(IMAGES, {about.module for about in contributions.about})
        self.assertTrue(any(entry[0] == IMAGES for entry in contributions.subtitles))
        self.assertTrue(any(module == IMAGES for module, _ in contributions.announcements))

    async def test_backend_turns_tga_into_png_through_the_gui_api(self):
        chunk = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
            self.tga(6, 4, (1, 2, 3)), type_hint='image/tga', extension='tga')
        api = importlib.import_module('modules.gui.server.viewers').ViewerApi(chunk)
        public = importlib.import_module('modules.images.public.viewer')
        content_type, data = await public.render_image_view(str(chunk.id), 'png', {}, api)
        self.assertEqual(content_type, 'image/png')
        self.assertEqual(data[:8], b'\x89PNG\r\n\x1a\n')
        kind, info = await public.render_image_view(str(chunk.id), 'info', {}, api)
        self.assertEqual((info['width_px'], info['height_px'], info['frame_count']), (6, 4, 1))

    async def test_expected_refusals_are_answers_not_exceptions(self):
        """Не картинка, нет кадра — ответ-структура с кодом (договор gui: исключение бекенда — поломка, 502 и
        оповещение); тело чанка кадр берёт сам операцией `gui.body`, у бекенда её нет."""
        public = importlib.import_module('modules.images.public.viewer')
        viewer_api = importlib.import_module('modules.gui.server.viewers').ViewerApi
        text = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(b'just text', type_hint=None,
                                                                                 extension='bin')
        self.assertEqual(await public.render_image_view(str(text.id), 'png', {}, viewer_api(text)),
                         ('application/vbdunit-intergentum-record', {'error': 'not_image'}))
        tga = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
            self.tga(6, 4, (1, 2, 3)), type_hint='image/tga', extension='tga')
        self.assertEqual(await public.render_image_view(str(tga.id), 'frame', {'index': 5}, viewer_api(tga)),
                         ('application/vbdunit-intergentum-record', {'error': 'no_frame'}))
        self.assertNotIn('body', public.OPS)
        raw = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(bytes(4 * 6), type_hint='image/bgra8',
                                                                                extension='bin')
        self.assertEqual(await public.render_image_view(str(raw.id), 'png', {}, viewer_api(raw)),
                         ('application/vbdunit-intergentum-record', {'error': 'raw_needs_meta'}),
                         'сырьё без меты images.raw — показать нечем: ожидаемый отказ')

    async def test_raw_pixels_are_shown_by_the_meta_from_the_gui_api(self):
        """Решение владельца 27.10, gui v26.114: `api.meta()` отдаёт мету чанка — бекенд показывает сырьё конвейера по
        размерам и формату из `images.raw` (кадры — `images.frame_bounds`)."""
        from kernel.entities.meta import AREA_SEMILOCAL
        from tests._support.frames import as_module
        public = importlib.import_module('modules.images.public.viewer')
        viewer_api = importlib.import_module('modules.gui.server.viewers').ViewerApi
        lib = importlib.import_module('modules.images.lib.microimg')
        pixels = bytes((200, 100, 50, 255)) * (6 * 4)
        chunk = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(pixels + pixels,
                                                                                  type_hint='image/bgra8', extension='raw')
        with as_module(IMAGES):
            chunk.meta.set(AREA_SEMILOCAL, 'images.raw', {'width_px': 6, 'height_px': 4, 'pixel_format': 'bgra8',
                                                          'loop_count': 0, 'direction': 'forward'})
            chunk.meta.set(AREA_SEMILOCAL, 'images.frame_bounds', [[0, 100], [len(pixels), 100]])
        api = viewer_api(chunk)
        kind, info = await public.render_image_view(str(chunk.id), 'info', {}, api)
        self.assertEqual((info['width_px'], info['height_px'], info['frame_count'], info['format']), (6, 4, 2, 'bgra8'))
        content_type, data = await public.render_image_view(str(chunk.id), 'frame', {'index': 1}, api)
        self.assertEqual(content_type, 'image/png')
        frame = lib.decode(data).frames[0]
        self.assertEqual((frame.meta.width, frame.meta.height), (6, 4))
        content_type, _data = await public.render_image_view(str(chunk.id), 'png', {}, api)
        self.assertEqual(content_type, 'image/apng')
        with as_module(IMAGES):
            chunk.meta.set(AREA_SEMILOCAL, 'images.raw', {'width_px': 7, 'height_px': 4, 'pixel_format': 'bgra8'})
        self.assertEqual(await public.render_image_view(str(chunk.id), 'png', {}, viewer_api(chunk)),
                         ('application/vbdunit-intergentum-record', {'error': 'raw_needs_meta'}), 'мета расходится с телом')

    async def test_float_raw_is_shown_after_normalize_to_8_bit(self):
        """Канон v26.170: float-сырьё (`image/gray32f`, `image/bgra32f`) — в манифесте просмотрщика и показывается после
        перевода в 8 бит `normalize` (диапазон значений кадра → 0…255); `info` называет исходный формат."""
        import array
        from kernel.entities.meta import AREA_SEMILOCAL
        from tests._support.frames import as_module
        public = importlib.import_module('modules.images.public.viewer')
        viewer_api = importlib.import_module('modules.gui.server.viewers').ViewerApi
        registry = importlib.import_module('modules.gui.public.viewers').registry_value()
        normalize = importlib.import_module('modules.images.state').CTX.kernel_normalize_type_hint_atomic
        for content_type in ('image/gray32f', 'image/bgra32f'):
            self.assertEqual(registry[normalize(content_type)]['viewer'], VIEWER, content_type)
        values = array.array('f', [-5.0, 0.0, 5.0, 15.0, 25.0, 35.0])
        if values.itemsize != 4:
            self.skipTest('float у этого интерпретатора не 32 бита')
        chunk = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
            values.tobytes(), type_hint='image/gray32f', extension='raw')
        with as_module(IMAGES):
            chunk.meta.set(AREA_SEMILOCAL, 'images.raw', {'width_px': 3, 'height_px': 2, 'pixel_format': 'gray32f',
                                                          'loop_count': 0, 'direction': 'forward'})
        api = viewer_api(chunk)
        kind, info = await public.render_image_view(str(chunk.id), 'info', {}, api)
        self.assertEqual((info['width_px'], info['height_px'], info['format']), (3, 2, 'gray32f'))
        content_type, data = await public.render_image_view(str(chunk.id), 'png', {}, api)
        self.assertEqual(content_type, 'image/png')
        frame = self.lib.decode(data).frames[0]
        gray = self.lib.convert(frame, 'gray8').data
        self.assertEqual((gray[0], gray[-1]), (0, 255), 'normalize: минимум кадра — чёрный, максимум — белый')


if __name__ == '__main__':
    unittest.main()
