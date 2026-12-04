# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui, этап Э9 (ТЗ gui §17; арх gui §4, §8, §10): просмотрщики чанков — скан `.gui/viewers/`
(негодные — оповещением), реестр в `hello`, строка документа со вставленными стилями и скриптами, файлы `assets/`,
труба к бекенд-части (публичная функция модуля; `backend.py` больше не принимается), кеш ответов, отказы (нет бекенда, нет чанка, поломка, срок),
регистрация публичной функцией и чужой тип, реестр в снимке."""
import importlib

from kernel.entities.chunks import TextChunk
from kernel.serialization import kernel_deserialize_non_atomic, kernel_serialize_non_atomic
from kernel.serialization.record import Record
from tests.stand.gui._support import PROBE, as_module
from tests.stand.gui.test_stream_stand import StreamCase

VIEWER_CALL = 0x10100
VIEWER_RESULT = 0x10101


class ViewersCase(StreamCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.stream = await self.open_stream()
        self.session = self.hello_of(self.stream)['session']
        self.agent_id = self.agent()

    def chunk(self, data, hint):
        with as_module('tester'):
            chunk = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint=hint)
        self.say(self.agent_id, 'вложение', chunk)
        return chunk

    async def seen(self, chunk):
        """Чанк попал в кадры интерфейса."""
        await self.broadcaster.tick()
        self.assertTrue(await self.wait_for(lambda: self.broadcaster.chunk_by_id(chunk.id.value) is chunk))

    async def call(self, viewer, chunk_id, op, args=None, session=None):
        body = kernel_serialize_non_atomic((Record(VIEWER_CALL, (1, 7, chunk_id, op, args or {})),))
        headers = {'X-Token': self.token, 'X-Session': session or self.session}
        return await self.request('POST', f'/api/viewer/{viewer}/call', headers, body)


class RegistryTest(ViewersCase):
    async def test_scan_registers_good_and_reports_broken(self):
        registry = self.hello_of(self.stream)['viewers']
        self.assertEqual(registry['text_x_probe'], {'viewer': f'{PROBE}.probe_view', 'interactive': True,
                                                    'wants_wheel': False, 'backend': True,
                                                    'view': {'zoom_step': 1.15, 'smooth': False, 'names': ['a', 'b']},
                                                    'native': False, 'inline': False})
        self.assertEqual(registry['text_x_probe_fn']['viewer'], f'{PROBE}.fn_view')
        self.assertNotIn('text_x_probe_none', registry, 'тип — нормализованной подсказкой (арх gui §4)')
        broken = {(n.payload['module'], n.payload['folder']) for n in
                  self.notifications(self.kernel, code='gui.viewer_manifest_invalid')}
        self.assertEqual(broken, {(PROBE, 'no_index'), (PROBE, 'zz_dup'), (PROBE, 'old_file')},
                         'нет index.html; тип уже у соседа по модулю; бекенд файлом backend.py')
        old = next(n for n in self.notifications(self.kernel, code='gui.viewer_manifest_invalid')
                   if n.payload['folder'] == 'old_file')
        self.assertIn('публичная функция', str(old.payload), 'отказ называет, как теперь надо')
        self.assertTrue(self.notifications(self.kernel, code='gui.viewer_registered'))

    async def test_embedded_viewer_is_available_by_id_without_a_chunk_type(self):
        viewers = importlib.import_module('modules.gui.public.viewers')
        viewer_id = f'{PROBE}.chart'
        self.assertTrue(viewers.viewer_by_id(viewer_id).embedded)
        self.assertNotIn(viewer_id, {entry['viewer'] for entry in viewers.registry_value().values()})
        good = await self.request('GET', f'/api/viewer/{viewer_id}/embedded', {'X-Token': self.token})
        self.assertEqual(good.status, 200)
        self.assertIn(b"viewer.on('data', draw)", bytes(good.body))
        bad = await self.request('GET', f'/api/viewer/{PROBE}.probe_view/embedded', {'X-Token': self.token})
        self.assertEqual(bad.status, 404)
        restored = viewers.Viewer.from_value(viewers.viewer_by_id(viewer_id).as_value())
        self.assertTrue(restored.embedded)
        old = restored.as_value()
        del old['embedded']
        self.assertFalse(viewers.Viewer.from_value(old).embedded)

    async def test_unbinding_the_last_chunk_type_keeps_a_declared_embedded_viewer(self):
        viewers = importlib.import_module('modules.gui.public.viewers')
        type_hint = 'application/x-probe-chart'
        with as_module(PROBE):
            self.kernel.modules.kernel_call_module_function_atomic(
                'gui', 'gui_register_chunk_viewer', type_hint, '.gui/viewers/chart')
            self.assertTrue(viewers.viewer_for_type(type_hint).embedded)
            self.kernel.modules.kernel_call_module_function_atomic('gui', 'gui_unregister_chunk_viewer', type_hint)
        self.assertIsNone(viewers.viewer_for_type(type_hint))
        self.assertTrue(viewers.viewer_by_id(f'{PROBE}.chart').embedded)

    async def test_public_function_registers_and_foreign_type_is_refused(self):
        with as_module(PROBE):
            self.kernel.modules.kernel_call_module_function_atomic(
                'gui', 'gui_register_chunk_viewer', 'application/x-extra', '.gui/viewers/fn_view',
                {'backend': 'gui_probe_viewer_render'})
        viewers = importlib.import_module('modules.gui.public.viewers')
        self.assertEqual(viewers.viewer_for_type('application/x-extra').id, f'{PROBE}.fn_view')
        with as_module('tester'):
            with self.assertRaises(viewers.ViewerTypeTakenError):
                self.kernel.modules.kernel_call_module_function_atomic(
                    'gui', 'gui_register_chunk_viewer', 'application/x-extra', '/tmp/x', {})
            with self.assertRaises(viewers.ViewerNotOwnedError):
                self.kernel.modules.kernel_call_module_function_atomic('gui', 'gui_unregister_chunk_viewer',
                                                                       'application/x-extra')
        with as_module(PROBE):
            self.kernel.modules.kernel_call_module_function_atomic('gui', 'gui_unregister_chunk_viewer',
                                                                   'application/x-extra')
        self.assertIsNone(viewers.viewer_for_type('application/x-extra'))
        await self.broadcaster.tick()
        from tests.stand.gui.test_stream_stand import NOTICE, records
        self.assertTrue(await self.wait_for(lambda: any(r.fields[2] == 'viewers'
                                                        for r in records(bytes(self.stream.body), NOTICE))),
                        'изменение реестра — окнам уведомлением')

    async def test_registry_rides_the_snapshot(self):
        main = importlib.import_module('modules.gui.main')
        value = main.get_i_state(None, None, lambda: ())
        self.assertIn('text_x_probe', value['types'])
        viewers = importlib.import_module('modules.gui.public.viewers')
        viewers.reset()
        self.assertIsNone(viewers.viewer_for_type('text/x-probe'))
        main.restore_state(None, value, (), None)
        self.assertEqual(viewers.viewer_for_type('text/x-probe').id, f'{PROBE}.probe_view')

    async def test_document_version_tracks_registration_and_reports_the_two_404s(self):
        viewers = importlib.import_module('modules.gui.public.viewers')
        viewer_id = f'{PROBE}.probe_view'
        original = viewers.i_state()
        self.addCleanup(viewers.restore, original)
        before = viewers.document_versions()[viewer_id]
        self.assertEqual(self.hello_of(self.stream)['viewer_documents'][viewer_id], before)
        viewers.restore(original)
        self.assertEqual(viewers.document_versions()[viewer_id], before)
        changed = {**original, 'viewers': [dict(item, folder='missing-fixture-directory')
                   if item['name'] == 'probe_view' else item for item in original['viewers']]}
        viewers.restore(changed)
        self.assertGreater(viewers.document_versions()[viewer_id], before)
        missing = await self.request('GET', f'/api/viewer/{viewer_id}', self.headers())
        self.assertEqual((missing.status, missing.headers['x-viewer-error']), (404, 'missing_files'))
        unknown = await self.request('GET', '/api/viewer/missing.viewer', self.headers())
        self.assertEqual((unknown.status, unknown.headers['x-viewer-error']), (404, 'unregistered'))
        self.assertNotIn(b'missing-fixture-directory', missing.body)


class InlineTest(ViewersCase):
    async def test_inline_by_manifest_or_setting_masks(self):
        """Показ прямо в ленте (владелец 03.11): поле `inline` манифеста; нет — маски `[viewer].inline_types`."""
        viewers = importlib.import_module('modules.gui.public.viewers')
        self.assertFalse(viewers.registry_value()['text_x_probe']['inline'], 'по умолчанию — ничего')
        self.state.SETTINGS.viewer.inline_types = ['text/*']
        self.assertTrue(viewers.registry_value()['text_x_probe']['inline'])
        self.state.SETTINGS.viewer.inline_types = ['text/x-probe-fn']
        value = viewers.registry_value()
        self.assertEqual((value['text_x_probe']['inline'], value['text_x_probe_fn']['inline']), (False, True))
        self.assertEqual(dict(viewers.options_of({'inline': True}))['inline'], True)
        self.assertIsNone(dict(viewers.options_of({}))['inline'], 'не сказано — решает настройка gui')


class DocumentTest(ViewersCase):
    async def test_document_inlines_styles_and_scripts_and_is_never_a_page(self):
        response = await self.request('GET', f'/api/viewer/{PROBE}.probe_view', self.headers())
        self.assertEqual(response.status, 200)
        text = response.body.decode('utf-8')
        self.assertLess(text.index('#v { color: red; }'), text.index('</head>'), 'стили — в head')
        self.assertLess(text.index('const tail'), text.index('</body>'), 'скрипты — перед </body>')
        self.assertIn('<\\/script>', text, 'закрывающий тег внутри скрипта экранирован')
        self.assertEqual(response.headers['content-type'], 'text/plain; charset=utf-8')
        self.assertEqual(response.headers['content-security-policy'], 'sandbox')
        again = await self.request('GET', f'/api/viewer/{PROBE}.probe_view', self.headers())
        self.assertEqual(again.body, response.body)

    async def test_assets_and_unknown(self):
        asset = await self.request('GET', f'/api/viewer/{PROBE}.probe_view/static/logo.svg', self.headers())
        self.assertEqual((asset.status, asset.headers['content-type']), (200, 'image/svg+xml'))
        self.assertEqual(asset.headers['content-security-policy'], 'sandbox')
        outside = await self.request('GET', f'/api/viewer/{PROBE}.probe_view/static/../backend.py', self.headers())
        self.assertEqual(outside.status, 404, 'за папку assets не выйти')
        self.assertEqual((await self.request('GET', '/api/viewer/nope.view', self.headers())).status, 404)
        self.assertEqual((await self.request('GET', f'/api/viewer/{PROBE}.probe_view', {})).status, 401)


class CallTest(ViewersCase):
    async def test_backend_bytes_struct_and_cache(self):
        chunk = self.chunk(b'PRB1' + bytes(100), 'text/x-probe')
        await self.seen(chunk)
        response = await self.call(f'{PROBE}.probe_view', chunk.id.value, 'page', {'page': 3})
        self.assertEqual((response.status, response.headers['content-type'], response.body), (200, 'image/png',
                                                                                              b'page-3'))
        info = await self.call(f'{PROBE}.probe_view', chunk.id.value, 'info', {'language': 'en'})
        self.assertEqual(info.headers['content-type'], 'application/vbdunit-intergentum-record')
        record = kernel_deserialize_non_atomic(info.body)[0][0]
        self.assertEqual((record.label, record.fields[1]), (VIEWER_RESULT, 7))
        self.assertEqual(record.fields[2], {'size': 104, 'head': b'PRB1', 'language': 'en'})
        probe = importlib.import_module(f'modules.{PROBE}.main')
        before = len(probe.VIEW_CALLS)
        await self.call(f'{PROBE}.probe_view', chunk.id.value, 'page', {'page': 3})
        self.assertEqual(len(probe.VIEW_CALLS), before, 'тот же вопрос по неизменному чанку — из кеша')

    async def test_view_section_accepts_only_simple_values(self):
        viewers = importlib.import_module('modules.gui.public.viewers')
        self.assertEqual(dict(viewers.options_of({'view': {'a': 1, 'b': ['x', 2]}}))['view'], (('a', 1), ('b', ('x', 2))))
        for bad in ({'a': {'nested': 1}}, {'a': [[1]]}, {'': 1}, 'text', {'a': None}):
            with self.assertRaises(ValueError, msg=repr(bad)):
                viewers.options_of({'view': bad})

    async def test_api_gives_chunk_meta_by_visibility(self):
        """Мета чанка бекенд-части (решение архитектора 27.10): видимая тому, от чьего имени идёт вызов."""
        from kernel.entities.meta import AREA_GLOBAL, AREA_LOCAL
        chunk = self.chunk(b'xyz', 'text/x-probe-fn')
        with as_module(PROBE):
            chunk.meta.set(AREA_GLOBAL, 'width_px', 640)
            chunk.meta.set(AREA_LOCAL, 'raw', 'bgra8')
        with as_module('tester'):
            chunk.meta.set(AREA_LOCAL, 'secret', 'чужое')
        await self.seen(chunk)
        response = await self.call(f'{PROBE}.fn_view', chunk.id.value, 'meta')
        meta = kernel_deserialize_non_atomic(response.body)[0][0].fields[2]['meta']
        self.assertEqual(meta.get('width_px'), 640)
        self.assertEqual(meta.get(f'{PROBE}/raw'), 'bgra8', 'свой локальный ключ поставщику виден')
        self.assertNotIn('tester/secret', meta, 'чужой локальный — нет')

    async def test_backend_reads_machine_files_with_its_own_context(self):
        """Бекенд-часть — код своего модуля (решение владельца 28.10): файлы машины читает своим контекстом, актами
        `fs.*`, как любой код модуля; `api` от gui для этого не нужен."""
        import os
        folder = self.tmp_dir('viewer-files-')
        path = os.path.join(folder, 'neighbour.bin')
        with open(path, 'wb') as file:
            file.write(b'0123456789')
        chunk = self.chunk(b'PRB1', 'text/x-probe')
        await self.seen(chunk)
        response = await self.call(f'{PROBE}.probe_view', chunk.id.value, 'file', {'path': path, 'dir': folder})
        self.assertEqual(response.status, 200, response.body)
        answer = kernel_deserialize_non_atomic(response.body)[0][0].fields[2]
        self.assertEqual((answer['window'], answer['whole']), (b'234', b'0123456789'))
        self.assertEqual((answer['info']['size'], answer['info']['is_file'], answer['info']['is_dir']), (10, True, False))
        self.assertEqual(answer['listing'], ['neighbour.bin'])
        missing = await self.call(f'{PROBE}.probe_view', chunk.id.value, 'file',
                                  {'path': os.path.join(folder, 'nope'), 'exists': False})
        self.assertIsNone(kernel_deserialize_non_atomic(missing.body)[0][0].fields[2]['info'])

    async def test_api_gives_the_chunk_itself(self):
        """Сам чанк бекенд-части (письмо сессии архивов 28.10): позвать свой эффектор без копии тела."""
        chunk = self.chunk(b'xyz', 'text/x-probe-fn')
        await self.seen(chunk)
        response = await self.call(f'{PROBE}.fn_view', chunk.id.value, 'chunk')
        self.assertEqual(kernel_deserialize_non_atomic(response.body)[0][0].fields[2], {'same': True, 'size': 3})

    async def test_public_function_backend_gets_the_api(self):
        chunk = self.chunk(b'xyz', 'text/x-probe-fn')
        await self.seen(chunk)
        response = await self.call(f'{PROBE}.fn_view', chunk.id.value, 'any')
        self.assertEqual((response.status, response.body), (200, b'fn any 3'))

    async def test_refusals(self):
        chunk = self.chunk(b'PRB1', 'text/x-probe')
        await self.seen(chunk)
        self.assertEqual((await self.call(f'{PROBE}.probe_view', 'chunk_nope', 'page')).status, 404)
        self.assertEqual((await self.call(f'{PROBE}.probe_view', chunk.id.value, 'page', session='nope')).status, 403)
        broken = await self.call(f'{PROBE}.probe_view', chunk.id.value, 'boom')
        self.assertEqual(broken.status, 502)
        self.assertIn(b'probe viewer broke', broken.body)
        self.assertNotIn(b'Traceback', broken.body)
        self.assertTrue(self.notifications(self.kernel, code='gui.viewer_backend_failed'))
        bad = await self.request('POST', f'/api/viewer/{PROBE}.probe_view/call',
                                 {'X-Token': self.token, 'X-Session': self.session}, b'not a record')
        self.assertEqual(bad.status, 400)

    async def test_slow_backend_times_out(self):
        chunk = self.chunk(b'PRB1', 'text/x-probe')
        await self.seen(chunk)
        self.state.SETTINGS.viewer.call_timeout_s = 1
        try:
            response = await self.call(f'{PROBE}.probe_view', chunk.id.value, 'slow')
        finally:
            self.state.SETTINGS.viewer.call_timeout_s = 60
        self.assertEqual(response.status, 504)

    async def test_standard_ops_answer_without_a_backend(self):
        """Общие операции gui (решение архитектора 27.10): просмотрщик без своей бекенд-части берёт байты чанка и свои
        файлы у gui."""
        chunk = self.chunk(b'0123456789', 'image/png')
        await self.seen(chunk)
        with as_module(PROBE):
            self.kernel.modules.kernel_call_module_function_atomic('gui', 'gui_register_chunk_viewer',
                                                                   'text/x-plain-view', '.gui/viewers/fn_view', {})
        viewer = f'{PROBE}.fn_view'
        info = await self.call(viewer, chunk.id.value, 'gui.info')
        record = kernel_deserialize_non_atomic(info.body)[0][0]
        self.assertEqual(record.fields[2], {'size': 10, 'type': 'image/png'})
        whole = await self.call(viewer, chunk.id.value, 'gui.body')
        self.assertEqual((whole.status, whole.headers['content-type'], whole.body), (200, 'image/png', b'0123456789'))
        window = await self.call(viewer, chunk.id.value, 'gui.body', {'offset': 3, 'size': 4})
        self.assertEqual(window.body, b'3456')
        self.assertEqual((await self.call(viewer, chunk.id.value, 'gui.body', {'offset': -1})).status, 400)
        asset = await self.call(f'{PROBE}.probe_view', chunk.id.value, 'gui.asset', {'name': 'logo.svg'})
        self.assertEqual((asset.status, asset.headers['content-type']), (200, 'image/svg+xml'))
        self.assertEqual((await self.call(f'{PROBE}.probe_view', chunk.id.value, 'gui.asset',
                                          {'name': '../backend.py'})).status, 404, 'за папку assets не выйти')
        self.assertEqual((await self.call(viewer, chunk.id.value, 'gui.nope')).status, 404)
        self.assertEqual((await self.call(viewer, 'chunk_nope', 'gui.body')).status, 404)

    async def test_viewer_without_backend_is_404(self):
        chunk = self.chunk(b'x', 'text/x-probe')
        await self.seen(chunk)
        viewers = importlib.import_module('modules.gui.public.viewers')
        with as_module(PROBE):
            self.kernel.modules.kernel_call_module_function_atomic('gui', 'gui_register_chunk_viewer',
                                                                   'text/x-plain-view', '.gui/viewers/fn_view', {})
        self.assertFalse(viewers.viewer_for_type('text/x-plain-view').has_backend)
        response = await self.call(f'{PROBE}.fn_view', chunk.id.value, 'page')
        self.assertEqual(response.status, 404)
