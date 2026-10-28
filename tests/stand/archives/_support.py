# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля архивов: настоящее ядро с менеджерами тулов и мультимодальности (пул воркеров настоящий:
разбор, извлечение и сборка исполняются в процессах-воркерах), настоящий модуль `modules/archives` и модуль файлов
(распаковка на диск идёт через его `canonize_path` и затенённые акты `fs.*`). Копии модулей — одна на процесс тестов;
рабочая папка копии модуля файлов — свой временный каталог.

Архивы стенд собирает стандартной библиотекой (`zipfile`, `tarfile` — данные теста, не путь кода модуля) и берёт
образцы rar и 7z из `fixtures/` (из репозитория библиотеки; пароли зашифрованных — `TestPass123` у 7z, `12345` у rar5).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import io
import os
import shutil
import tarfile
import tempfile
import zipfile

from tests.base import ROOT
from tests._support.module_packages import load_modules
from tests._support.waiting import within
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase

__all__ = ('ArchivesStandCase', 'MODULE', 'PASSWORD', 'RAR_PASSWORD', 'FIXTURES')

MODULE = 'archives'
FILES = 'files'
PASSWORD = 'TestPass123'
RAR_PASSWORD = '12345'
FIXTURES = os.path.join(os.path.dirname(__file__), 'fixtures')
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
_SET = []


def module_set():
    """Папка набора: копии модулей архивов и файлов; рабочая папка модуля файлов — `workspace` рядом."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-archives-')
        atexit.register(shutil.rmtree, folder, True)
        ignore = shutil.ignore_patterns('__pycache__', 'tests')
        for name in (MODULE, FILES):
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name), ignore=ignore)
        workspace = os.path.join(folder, 'workspace')
        os.makedirs(workspace)
        settings = os.path.join(folder, FILES, 'settings.toml')
        with open(settings, encoding='utf-8') as handle:
            text = handle.read()
        with open(settings, 'w', encoding='utf-8') as handle:
            handle.write(text.replace('override = ""', f'override = {workspace!r}', 1))
        _SET.append((folder, workspace))
    return _SET[0]


def zip_bytes(members):
    """zip из `{имя: байты}` (имя на `/` — папка)."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as sink:
        for name, data in members.items():
            sink.writestr(name, data)
    return out.getvalue()


def tar_gz_bytes(members, link=None):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode='w:gz') as sink:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            sink.addfile(info, io.BytesIO(data))
        if link is not None:
            info = tarfile.TarInfo(link[0])
            info.type = tarfile.SYMTYPE
            info.linkname = link[1]
            sink.addfile(info)
    return out.getvalue()


def fixture(name):
    with open(os.path.join(FIXTURES, name), 'rb') as handle:
        return handle.read()


class ArchivesStandCase(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        folder, self.workspace = module_set()
        self.kernel = self.make_tools_kernel()
        self.addAsyncCleanup(self._shutdown_pool)
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async)    # выгрузка модуля файлов: тома снимаются
        load_modules(self.kernel, folder, {MODULE: {'critical': True}, FILES: {'critical': True}})
        self.room_id, self.root = self.room(self.kernel)
        self.engine = importlib.import_module(f'modules.{MODULE}.engine')

    async def _shutdown_pool(self):
        await within(self.kernel.multimodal.shutdown_pool_async(emergency=True))

    def chunk(self, data, hint=None, extension='bin'):
        return self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint=hint,
                                                                                   extension=extension)

    def zip(self, members=None):
        members = members if members is not None else {'docs/readme.txt': b'hello', 'data/n.csv': b'a,b\n1,2\n',
                                                        'empty/': b''}
        return self.chunk(zip_bytes(members), 'application/zip', 'zip')

    def fixture(self, name, hint=None):
        return self.chunk(fixture(name), hint, name.rsplit('.', 1)[-1])

    def effector(self, name):
        return self.kernel.multimodal.kernel_get_effector_atomic(name)

    async def call(self, name, **arguments):
        """Вызвать тул модуля → лента его активности целиком перед удалением."""
        feeds, launched = {}, []

        def grab(payload):
            if launched and payload.activity_id == launched[0]:
                feeds['feed'] = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(payload.activity_id).messages

        self.subscribe(self.kernel, BEFORE_DELETE, grab, module=f'grab-{name}')
        launched.append(self.launch(self.kernel, self.root, name, tuple(arguments.items())))
        await self.wait_gone(self.kernel, launched[0])
        return feeds['feed']

    async def answer(self, name, **arguments):
        return (await self.call(name, **arguments))[-1].chunks

    async def text(self, name, **arguments):
        return '\n'.join(chunk.text for chunk in await self.answer(name, **arguments) if hasattr(chunk, 'text'))

    async def body(self, chunk):
        return bytes(await chunk.read_all_async())
