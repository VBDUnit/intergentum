# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Регистрация веб-просмотрщика и подготовка страницы через GUI и пул."""
import importlib
from base64 import b64decode
from pathlib import Path
from tempfile import TemporaryDirectory

from kernel.serialization import kernel_deserialize_non_atomic, kernel_serialize_non_atomic
from kernel.serialization.record import Record
from tests.stand.gui._support import as_module, module_set
from tests.stand.gui.test_actions_stand import ActionsCase
from tests.stand.gui.test_viewers_stand import VIEWER_CALL

VIEWER = 'universal_access.html_viewer'
PIXEL = b'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a0c0AAAAASUVORK5CYII='
ARCHIVE = b"""MIME-Version: 1.0
Snapshot-Content-Location: https://example.test/article.html
Content-Type: multipart/related; boundary="saved"; type="text/html"; start="<main>"

--saved
Content-Type: text/css; charset=utf-8
Content-Location: https://example.test/view.css

h1 {color: navy}
.hero {background: url('hero.png')}
--saved
Content-Type: text/html; charset=utf-8
Content-ID: <main>
Content-Location: https://example.test/article.html

<!doctype html><html><head><link rel="stylesheet" href="view.css"></head>
<body><h1>Saved article</h1><img class="hero" src="cid:image"></body></html>
--saved
Content-Type: image/png
Content-ID: <image>
Content-Location: https://example.test/hero.png
Content-Transfer-Encoding: base64

iVBORw0KGgo=
--saved--
""".replace(b'\n', b'\r\n')


class HtmlViewerTest(ActionsCase):
    WITH_UNIVERSAL_ACCESS = True
    WITH_FILES = True
    TABLE = {**ActionsCase.TABLE, 'universal_access': {'critical': False}}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.addAsyncCleanup(self.kernel.multimodal.shutdown_pool_async, emergency=True)
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async)

    async def attach(self, data, hint=None, extension='bin'):
        with as_module('tester'):
            chunk = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
                data, type_hint=hint, extension=extension)
        self.say(self.agent_id, 'saved', chunk)
        await self.broadcaster.tick()
        self.assertTrue(await self.wait_for(lambda: self.broadcaster.chunk_by_id(chunk.id.value) is chunk))
        return chunk.id.value

    async def preview(self, source, manual=False, *, viewer=None):
        lease = await self.done('content_preview_begin', source=source, manual=manual, viewer=viewer)
        headers = {'X-Token': self.token, 'X-Session': self.session, 'X-Preview': lease['token']}
        for op in ('gui.preview', 'preview'):
            data = kernel_serialize_non_atomic((Record(VIEWER_CALL, (1, 7, source, op, {})),))
            answer = await self.request('POST', f'/api/viewer/{VIEWER}/call', headers, data)
            self.assertEqual(answer.status, 200, answer.body)
        await self.done('content_preview_end', token=lease['token'])
        return answer

    async def test_registered_viewer_opens_html_attachment(self):
        registry = self.hello_of(self.stream)['viewers']
        for hint in ('text_html', 'application_xhtml_xml', 'application_x_mimearchive'):
            self.assertEqual(registry[hint]['viewer'], VIEWER)
            self.assertFalse(registry[hint]['inline'])
            self.assertEqual(registry[hint]['preview_limits'], [64 << 20, 256 << 20])
        data = ('<!doctype html><html><head><meta charset="windows-1251"></head>'
                '<body class="article"><h1>Привет</h1><a href="https://example.test/">Link</a>'
                '<script>alert(1)</script><table><tr><td>Cell</td></tr></table></body></html>').encode('cp1251')
        source = await self.attach(data, 'text/html', 'html')
        response = await self.preview(source, viewer=VIEWER)
        self.assertEqual(response.headers['content-type'].split(';')[0], 'text/plain')
        preview = response.body.decode('utf-8')
        self.assertIn('<body class="article"><h1>Привет</h1>', preview)
        self.assertIn('<table><tr><td>Cell</td></tr></table>', preview)
        self.assertNotIn('<script', preview)
        self.assertNotIn('href=', preview)
        self.assertIn("default-src 'none'", preview)

    async def test_mhtml_recognizes_source_and_resolves_parts(self):
        source = await self.attach(ARCHIVE, extension='mht')
        detected = await self.done('content_detect', source=source, ticket='mhtml')
        self.assertEqual(detected['type'], 'application/x-mimearchive')
        response = await self.preview(source)
        self.assertIn(b'<h1>Saved article</h1>', response.body)
        self.assertIn(b'h1 {color: navy}', response.body)
        self.assertEqual(response.body.count(b'data:image/png;base64,iVBORw0KGgo='), 2)

    async def test_corruption_and_preview_budget_are_refusals(self):
        source = await self.attach(b'broken', 'application/x-mimearchive', 'mhtml')
        broken = await self.preview(source)
        self.assertEqual(kernel_deserialize_non_atomic(broken.body)[0][0].fields[2]['error'], 'broken')
        self.server.preview_budget.settings.auto_bytes = 2048
        source = await self.attach(b'<html><body>' + b'A' * 4096 + b'</body></html>', 'text/html', 'html')
        limited = await self.preview(source)
        self.assertEqual(kernel_deserialize_non_atomic(limited.body)[0][0].fields[2]['error'], 'preview_too_large')

    async def test_html_preview_limits_follow_viewer_and_window(self):
        html = await self.attach(b'<!doctype html><p>Saved page</p>', 'text/html', 'html')
        text = await self.attach(b'Only plain text.', 'text/plain', 'txt')
        automatic = await self.done('content_preview_begin', source=html, viewer=VIEWER)
        self.assertEqual(automatic['limit'], 64 << 20)
        for source, reason in ((html, 'busy'), (text, 'changed')):
            result = await self.intent('content_preview_begin', source=source, viewer=VIEWER, manual=True)
            self.assertEqual(result[:2], ('refused', reason), result)
        await self.done('content_preview_end', token=automatic['token'])
        manual = await self.done('content_preview_begin', source=html, viewer=VIEWER, manual=True)
        self.assertEqual(manual['limit'], 256 << 20)
        other = await self.intent('content_preview_begin', source=text)
        self.assertEqual(other[:2], ('refused', 'busy'), other)
        await self.done('content_preview_end', token=manual['token'])
        other = await self.done('content_preview_begin', source=text)
        self.assertEqual(other['limit'], 16 << 20)
        await self.done('content_preview_end', token=other['token'])

    async def test_saved_page_companions_are_scoped_and_retryable(self):
        root = Path(module_set(True, with_universal_access=True), 'workspace')
        folder = Path(self.enterContext(TemporaryDirectory(dir=root)))
        page = folder / 'Статья; пример.html'
        sidecar = folder / 'Статья; пример_files'
        sidecar.mkdir()
        pixel = b64decode(PIXEL)
        # PNG permits trailing bytes. The local raster is larger than the normal preview budget in this test.
        (sidecar / 'иконка.png').write_bytes(pixel + b'\0' * 4096)
        (folder / 'elsewhere.png').write_bytes(pixel)
        try:
            (sidecar / 'redirect.png').symlink_to(folder / 'elsewhere.png')
        except OSError:
            pass
        url = './Статья%3B%20пример_files/иконка.png'
        data = (f'<!doctype html><meta charset="utf-8"><h1>Local page</h1><img src="{url}?v=1" alt="local">'
                f'<img srcset="{url} 1x" alt="fallback"><img src="elsewhere.png" alt="outside">'
                '<img src="Статья; пример_files/%2e%2e/elsewhere.png" alt="parent">'
                '<img src="Статья; пример_files/redirect.png" alt="redirect">'
                f'<img src="https://example.test/{url}" alt="remote">').encode()
        page.write_bytes(data)
        tree = importlib.import_module('modules.files.tree_scan')
        self.assertTrue(await self.wait_for(lambda: tree.entry_id_of(str(page)) is not None, 10))
        result = await self.result_of('view_file_open', id=tree.entry_id_of(str(page)))
        self.assertEqual(result['status'], 'done', result)
        opened = result['value']
        self.server.preview_budget.settings.auto_bytes = 4096
        normal = await self.preview(opened['source'])
        self.assertEqual(kernel_deserialize_non_atomic(normal.body)[0][0].fields[2]['error'], 'preview_too_large')
        enlarged = await self.preview(opened['source'], manual=True)
        self.assertEqual(enlarged.body.count(b'src="data:image/png;base64,'), 2)
        for alt in (b'outside', b'parent', b'redirect', b'remote'):
            self.assertIn(b'<img alt="' + alt + b'">', enlarged.body)
        attachment = await self.attach(data, 'text/html', 'html')
        self.assertNotIn(b'src="', (await self.preview(attachment)).body)

    async def test_opens_large_saved_page_from_files_without_html_tag(self):
        path = Path(module_set(True, with_universal_access=True), 'workspace', 'local.htm')
        path.write_bytes(b'<!--' + b'A' * 2048 + b'--><head><title>Page</title></head>'
                         b'<body><h1>Local page</h1>' + b'<p>Local page</p>' * 141000 + b'</body>')
        self.addCleanup(path.unlink, missing_ok=True)
        tree = importlib.import_module('modules.files.tree_scan')
        self.assertTrue(await self.wait_for(lambda: tree.entry_id_of(str(path)) is not None, 10))
        entry = tree.entry_id_of(str(path))
        read = await self.result_of('fs_read', id=entry, offset=0, limit=256 * 1024)
        self.assertEqual(read['status'], 'done', read.get('reason'))
        self.assertEqual(read['value']['hint'], 'text/html')
        result = await self.result_of('view_file_open', id=entry)
        self.assertEqual(result['status'], 'done', result)
        opened = result['value']
        self.assertEqual(opened['viewer']['viewer'], VIEWER)
        response = await self.preview(opened['source'])
        self.assertIn(b'<h1>Local page</h1>', response.body)
        self.assertGreater(len(response.body), 2 * 1024 * 1024)
