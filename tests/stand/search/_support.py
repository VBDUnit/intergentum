# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля поиска: настоящее ядро с менеджером тулов, настоящий модуль `modules/search` и дамми
`tests/_dummies/search_stand/` — подставной `net` (акт `net.http_client.request` поверх «сети» в памяти: записанные
страницы выдачи DuckDuckGo из `data/`; живая сеть к поисковикам из среды разработки закрыта прокси) и два модуля с
провайдерами в `.search/`. Набор — копия папок, одна на процесс тестов.

Акт `net.http_client.request` — акт модуля `net`, а не ядра: затенить его нельзя (затеняются только акты ядра,
навык acts §10), поэтому внешний мир стенда — подставной поставщик акта под тем же именем и паспортом.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile

from tests.base import ROOT
from tests._support.frames import as_module
from tests._support.module_packages import load_modules
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase

__all__ = ('SearchStandCase', 'MODULE', 'DATA', 'ENDPOINT')

MODULE = 'search'
DUMMIES = ('net', 'wiki_one', 'wiki_two')
SOURCE_DIR = os.path.join(ROOT, 'modules', MODULE)
DUMMY_DIR = os.path.join(ROOT, 'tests', '_dummies', 'search_stand')
DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')
#: Адрес выдачи из `settings.toml` модуля (поставка) — страницы стенда кладутся по нему.
ENDPOINT = 'https://html.duckduckgo.com/html/'
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
#: Период грубых часов ядра стенда: срок провайдера меряется секундомером, тесту не нужно ждать секундами.
CLOCK_PERIOD_MS = 50
_SET = []


def module_set():
    """Папка набора с копиями модуля и дамми — одна на процесс тестов."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-search-')
        atexit.register(shutil.rmtree, folder, True)
        shutil.copytree(SOURCE_DIR, os.path.join(folder, MODULE), ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        for name in DUMMIES:
            shutil.copytree(os.path.join(DUMMY_DIR, name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__'))
        _SET.append(folder)
    return _SET[0]


class SearchStandCase(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel(kernel_clock_period_ms=CLOCK_PERIOD_MS)
        self.report = load_modules(self.kernel, module_set(), {name: {'critical': False} for name in (MODULE,) + DUMMIES})
        self.assertEqual(self.report.failed, {}, 'модули стенда не загрузились')
        self.room_id, self.root = self.room(self.kernel)
        self.state = importlib.import_module(f'modules.{MODULE}.state')
        self.types = importlib.import_module(f'modules.{MODULE}.types')
        self.web = importlib.import_module('modules.net.web')
        self.assertTrue(await self.wait_for(self.state.READY.is_set), 'перечень провайдеров не собран')

    # --- «сеть» ---

    def page(self, name, url=ENDPOINT, status=200, headers=None):
        with open(os.path.join(DATA, name), 'rb') as f:
            body = f.read()
        self.web.page(url, body, status, headers)

    # --- публичные функции по процедуре вызова (как модуль-клиент) ---

    async def search(self, query, provider=None):
        with as_module('tester'):
            return await self.kernel.modules.kernel_call_module_function_async(MODULE, 'search_web', query, provider)

    @staticmethod
    def title(item):
        """Заголовок пункта-словаря — первый текстовый чанк (конвенция пункта)."""
        texts = [chunk.text for chunk in item['chunks'] if hasattr(chunk, 'text')]
        return texts[0] if texts else ''

    @staticmethod
    def annotation(item):
        return '\n'.join([chunk.text for chunk in item['chunks'] if hasattr(chunk, 'text')][1:])

    def providers(self):
        with as_module('tester'):
            return self.kernel.modules.kernel_call_module_function_atomic(MODULE, 'search_list_providers')

    # --- тул ---

    async def call(self, **arguments):
        """Вызвать `web_search` → финальное сообщение его ленты (перед удалением активности)."""
        feeds, launched = {}, []

        def grab(payload):
            if launched and payload.activity_id == launched[0]:
                feeds['feed'] = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(payload.activity_id).messages

        self.subscribe(self.kernel, BEFORE_DELETE, grab, module='grab-web-search')
        launched.append(self.launch(self.kernel, self.root, 'web_search', tuple(arguments.items())))
        await self.wait_gone(self.kernel, launched[0])
        return feeds['feed'][-1]

    @staticmethod
    def chunks_of(message):
        """Чанки сообщения: у снимка ленты — поле, у живого сообщения — неатомарное чтение."""
        chunks = getattr(message, 'chunks', None)
        return chunks if chunks is not None else message.chunks_non_atomic()

    def text_of(self, message):
        return '\n'.join(chunk.text for chunk in self.chunks_of(message) if hasattr(chunk, 'text'))

    @staticmethod
    def meta_of(message, key):
        """Глобальный ключ меты сообщения-снимка ленты (мета снимка — пары «ключ → значение»)."""
        for meta_key, value in message.meta:
            if meta_key.area == 'global' and meta_key.name == key:
                return value
        return None
