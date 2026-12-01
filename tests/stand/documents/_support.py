# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля документов: настоящее ядро с менеджерами тулов и мультимодальности (пул воркеров настоящий:
разбор, сборка и рисование документов исполняются в процессах-воркерах) и настоящий модуль `modules/documents`,
загруженный явной дверью из набора одного модуля (копия папки — одна на процесс тестов). Документы стенд готовит
библиотеками модуля (они — данные теста, не путь кода модуля); рисует встроенными шрифтами (`system_fonts = false`),
чтобы результат не зависел от машины.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import io
import os
import shutil
import tempfile
import zipfile

from tests.base import ROOT
from tests._support.module_packages import load_modules
from tests._support.waiting import within
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase

__all__ = ('DocumentsStandCase', 'MODULE')

MODULE = 'documents'
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
SOURCE_DIR = os.path.join(ROOT, 'modules', MODULE)
_SETS = {}

DOCX = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
PPTX = 'application/vnd.openxmlformats-officedocument.presentationml.presentation'
XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
PDF = 'application/pdf'


def rewrite_ooxml(data, part, transform):
    buffer = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(buffer, 'w') as destination:
        for member in source.infolist():
            contents = source.read(member)
            destination.writestr(member, transform(contents) if member.filename == part else contents)
    return buffer.getvalue()


def module_set(with_files=False):
    """Папка набора с копией модуля — одна на процесс тестов; шрифты рисования — встроенные."""
    if with_files not in _SETS:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-documents-')
        atexit.register(shutil.rmtree, folder, True)
        target = os.path.join(folder, MODULE)
        shutil.copytree(SOURCE_DIR, target, ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        settings = os.path.join(target, 'settings.toml')
        with open(settings, encoding='utf-8') as source:
            text = source.read()
        with open(settings, 'w', encoding='utf-8') as sink:
            sink.write(text.replace('system_fonts = true', 'system_fonts = false'))
        if with_files:
            files = os.path.join(folder, 'files')
            shutil.copytree(os.path.join(ROOT, 'modules', 'files'), files,
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
            workspace = os.path.join(folder, 'workspace')
            os.mkdir(workspace)
            settings = os.path.join(files, 'settings.toml')
            with open(settings, encoding='utf-8') as source:
                text = source.read()
            with open(settings, 'w', encoding='utf-8') as sink:
                sink.write(text.replace('override = ""', f'override = {workspace!r}'))
        _SETS[with_files] = folder
    return _SETS[with_files]


class DocumentsStandCase(ToolsAsyncContractCase):
    OVERRIDES = {}
    WITH_FILES = False

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel(**self.OVERRIDES)
        self.addAsyncCleanup(self._shutdown_pool)
        table = {MODULE: {'critical': True}}
        if self.WITH_FILES:
            table['files'] = {'critical': True}
        load_modules(self.kernel, module_set(self.WITH_FILES), table)
        self.room_id, self.root = self.room(self.kernel)
        self.engine = importlib.import_module(f'modules.{MODULE}.engine')

    async def _shutdown_pool(self):
        await within(self.kernel.multimodal.shutdown_pool_async(emergency=True))

    # --- документы ---

    def chunk(self, data, hint=None, extension='bin'):
        return self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint=hint,
                                                                                   extension=extension)

    def docx(self, markdown='# Договор\n\nСрок договора — один год.\n\n| Пункт | Сумма |\n|---|---|\n| аванс | 100 |'):
        return self.chunk(self.engine.create(markdown, to='docx'), DOCX, 'docx')

    def pdf(self, markdown='# Раздел\n\nТекст про ёлку и срок.', profile='gost-7.32'):
        return self.chunk(self.engine.create(markdown, to='pdf', profile=profile), PDF, 'pdf')

    def pptx(self, slides=('Итоги', 'План')):
        html = '<presentation>' + ''.join(f'<slide><h1>{title}</h1></slide>' for title in slides) + '</presentation>'
        return self.chunk(self.engine.create(html, to='pptx', markup='html'), PPTX, 'pptx')

    def xlsx(self):
        html = '<workbook><sheet name="Продажи"><table><tr><td>месяц</td><td>сумма</td></tr><tr><td>май</td>' \
               '<td>10</td></tr></table></sheet></workbook>'
        return self.chunk(self.engine.create(html, to='xlsx', markup='html'), XLSX, 'xlsx')

    def effector(self, name):
        return self.kernel.multimodal.kernel_get_effector_atomic(name)

    # --- тулы ---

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
        """Чанки финального сообщения тула."""
        return (await self.call(name, **arguments))[-1].chunks

    async def text(self, name, **arguments):
        """Текст финального сообщения тула (текстовые чанки подряд)."""
        return '\n'.join(chunk.text for chunk in await self.answer(name, **arguments) if hasattr(chunk, 'text'))

    async def body(self, chunk):
        return bytes(await chunk.read_all_async())
