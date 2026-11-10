# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля скачивания: настоящее ядро с менеджером тулов и снимками, настоящие модули `download` и `files`
(путь — его `canonize_path`, диск — затенённые им акты `fs.*`; рабочая папка копии — свой временный каталог) и
поддельные `net` (подставной HTTP-сервер в памяти под настоящими именами актов), `compress` (`compress_chunks`) и
`inference` (`inference_get_provider_list`). Копии модулей — одна на процесс тестов. Тулы запускает сам тест от имени
«распознавателя»; ответ стенд снимает в момент смерти активности, ленту — целиком перед удалением.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import collections
import importlib
import os
import shutil
import tempfile

from kernel.launch_config import LaunchConfiguration
from kernel.tools import TOOL_FINISHED
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.contract.kernel.snapshots._support import SnapshotsAsyncContractCase
from tests.stand.roles._support import _FAKE_INFERENCE

__all__ = ('DownloadStandCase', 'Outcome', 'URL', 'brotli_stored')

MODULE = 'download'
HERE = os.path.dirname(os.path.abspath(__file__))
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
#: Период грубых часов ядра стенда: секундомеры (прогресс, буфер, ожидания) тикают быстро.
CLOCK_PERIOD_MS = 50
URL = 'https://example.test/files/report.bin'
Outcome = collections.namedtuple('Outcome', 'outcome text message feed')
_SET = []


def brotli_stored(data, block=65536):
    """Поток brotli из несжатых мета-блоков (RFC 7932 §9.2: `ISUNCOMPRESSED`) — кодировщика brotli в stdlib нет, а
    распаковщику модуля такой поток законен целиком: заголовки блоков, выравнивание, пустой последний блок."""
    out = bytearray()
    state = [0, 0]                          # накопленные биты и их число (младшие — первыми)

    def bits(value, count):
        state[0] |= value << state[1]
        state[1] += count
        while state[1] >= 8:
            out.append(state[0] & 0xFF)
            state[0] >>= 8
            state[1] -= 8

    def align():
        if state[1]:
            out.append(state[0] & 0xFF)
            state[0] = state[1] = 0

    bits(0, 1)                              # WBITS = 16
    for start in range(0, len(data), block):
        part = data[start:start + block]
        bits(0, 1)                          # ISLAST = 0
        bits(0, 2)                          # MNIBBLES = 4
        bits(len(part) - 1, 16)             # MLEN - 1
        bits(1, 1)                          # ISUNCOMPRESSED
        align()
        out.extend(part)
    bits(1, 1)                              # ISLAST
    bits(1, 1)                              # ISLASTEMPTY
    align()
    return bytes(out)


def module_set():
    """Папка набора: копии `download` и `files`, подделки `net`, `compress`, `inference`; рабочая папка —
    `workspace`."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-download-')
        atexit.register(shutil.rmtree, folder, True)
        ignore = shutil.ignore_patterns('__pycache__', 'tests')
        for name in (MODULE, 'files'):
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name), ignore=ignore)
        shutil.copytree(os.path.join(HERE, 'fake_net'), os.path.join(folder, 'net'), ignore=ignore)
        shutil.copytree(os.path.join(HERE, 'fake_compress'), os.path.join(folder, 'compress'), ignore=ignore)
        os.makedirs(os.path.join(folder, 'inference'))
        with open(os.path.join(folder, 'inference', 'main.py'), 'w', encoding='utf-8') as handle:
            handle.write(_FAKE_INFERENCE)
        workspace = os.path.join(folder, 'workspace')
        os.makedirs(workspace)
        settings = os.path.join(folder, 'files', 'settings.toml')
        with open(settings, encoding='utf-8') as handle:
            text = handle.read()
        with open(settings, 'w', encoding='utf-8') as handle:
            handle.write(text.replace('override = ""', f'override = {workspace!r}', 1))
        _SET.append((folder, workspace))
    return _SET[0]


class DownloadStandCase(SnapshotsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        folder, self.workspace = module_set()
        for name in os.listdir(self.workspace):
            path = os.path.join(self.workspace, name)
            shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
        self.kernel = self.make_snapshot_kernel(kernel_clock_period_ms=CLOCK_PERIOD_MS,
                                                launch=LaunchConfiguration(settings_dir=self.tmp_dir('dl-settings-')))
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async)
        table = {MODULE: {'critical': False}, 'files': {'critical': True}, 'net': {'critical': True},
                 'compress': {'critical': False}, 'inference': {'critical': False}}
        load_modules(self.kernel, folder, table)
        self.room_id, self.root = self.room(self.kernel)
        self.net = importlib.import_module('modules.net.main')
        self.compress = importlib.import_module('modules.compress.main')
        self.inference = importlib.import_module('modules.inference.main')
        self.state = importlib.import_module(f'modules.{MODULE}.state')
        settings = self.state.SETTINGS
        settings.progress.min_seconds = 0          # прогресс — на каждой порции, если сдвинулся процент
        self._last, self._finished, self._feeds = {}, {}, {}
        self.subscribe(self.kernel, BEFORE_DELETE, self._keep, module='stand-last')
        self.subscribe(self.kernel, TOOL_FINISHED, self._keep_finished, module='stand-finished')

    def _keep(self, payload):
        if payload.last_message is not None:
            self._last[payload.activity_id] = payload.last_message
        try:
            self._feeds[payload.activity_id] = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(
                payload.activity_id).messages
        except LookupError:
            pass
        return None

    def _keep_finished(self, payload):
        self._finished[payload.activity_id] = payload
        return None

    # --- сервер ---

    def serve(self, url=URL, **resource):
        self.net.SERVER[url] = resource
        return url

    def requests(self, method=None):
        return [item for item in self.net.LOG if method is None or item[0] == method]

    # --- тулы ---

    def start(self, name, **arguments):
        return self.launch(self.kernel, self.root, name, tuple(arguments.items()))

    async def finished(self, activity_id, seconds=60):
        await self.wait_gone(self.kernel, activity_id, seconds=seconds)
        message = self._last.get(activity_id)
        text = ''
        if message is not None:
            text = ''.join(chunk.text for chunk in message.chunks_non_atomic() if hasattr(chunk, 'text'))
        return Outcome(self._finished[activity_id].outcome, text, message, self._feeds.get(activity_id, ()))

    async def call(self, name, **arguments):
        return await self.finished(self.start(name, **arguments))

    def path(self, *parts):
        return os.path.join(self.workspace, *parts)

    def read(self, *parts):
        with open(self.path(*parts), 'rb') as handle:
            return handle.read()

    def write(self, data, *parts):
        with open(self.path(*parts), 'wb') as handle:
            handle.write(data)

    def feed(self, activity_id):
        return self.kernel.activities.kernel_get_feed_snapshot_non_atomic(activity_id).messages
