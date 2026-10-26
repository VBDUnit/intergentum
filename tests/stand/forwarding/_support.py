# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля пересылки (ТЗ 2.4 часть II §6): настоящее ядро с менеджером тулов, настоящий модуль
`modules/forwarding`, загруженный явной дверью из набора одного модуля (копия папки — одна на процесс тестов:
пакет `modules.forwarding` живёт в процессе один раз, правило менеджера модулей). Инференса и распознавателя нет:
слот ставит сам тест от имени «распознавателя» — так же, как это делает распознаватель по канону 110 (0 чанков,
`answer=true`, автор — запущенная инструментальная активность, `compress.disable` +1).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import shutil
import tempfile

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from tests._support.module_packages import load_modules
from tests._support.frames import as_module
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import (A, TOOL_FINISHED, ToolsAsyncContractCase, as_activity,
                                                          keep)

__all__ = ('ForwardingStandCase', 'A', 'TOOL_FINISHED', 'as_module', 'as_activity', 'keep', 'MODULE', 'RECOGNIZER',
           'BEFORE_DELETE', 'AFTER_DELETE', 'AFTER_ADD', 'AFTER_REPLACE_OR_ADD')

MODULE = 'forwarding'
#: Имя «распознавателя» — владельца полулокального ключа `answer` (реестр 120).
RECOGNIZER = 'recognizer'
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
AFTER_DELETE = 'after_kernel_delete_activity_atomic'
AFTER_ADD = 'after_kernel_add_message_atomic'
AFTER_REPLACE_OR_ADD = 'after_kernel_replace_or_add_message_atomic'
SOURCE_DIR = os.path.join(ROOT, 'modules', MODULE)
_SET = []


def module_set():
    """Папка набора с копией модуля пересылки — одна на процесс тестов."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-forwarding-')
        atexit.register(shutil.rmtree, folder, True)
        shutil.copytree(SOURCE_DIR, os.path.join(folder, MODULE), ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SET.append(folder)
    return _SET[0]


class ForwardingStandCase(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        self.acts = self.kernel.activities
        self.tools = self.kernel.tools
        load_modules(self.kernel, module_set(), {MODULE: {'critical': True}})
        self.room_id, self.root = self.room(self.kernel)
        self.gate = []

        async def waiting(answer='released'):
            while not self.gate:
                await self.wait_for(lambda: self.gate, 0.05)
            return answer

        async def instant(answer='done'):
            return answer

        self.register(self.kernel, 'waiting', waiting, (A('answer', optional=True),))
        self.register(self.kernel, 'instant', instant, (A('answer', optional=True),))

    def release(self):
        self.gate.append(True)

    def put_slot(self, emitter_id, author_id, *, answer=True, chunks=(), disable=1, author_override=True):
        """Слот ответа как его ставит распознаватель: от имени «распознавателя», в конец ленты эмиттера."""
        message = Message(tuple(chunks), author=author_id)
        with as_module(RECOGNIZER):
            if answer:
                message.meta.set(AREA_SEMILOCAL, 'answer', True)
            if disable is not None:
                message.meta.set(AREA_GLOBAL, 'compress.disable', disable)
            if author_override:
                message.meta.set(AREA_SEMILOCAL, 'inference.author_override', 'tool')
            return self.acts.kernel_add_message_atomic(emitter_id, message)

    def add_text(self, activity_id, text, *, author=None, meta=()):
        """Сообщение в ленту от имени тестового модуля; `meta` — пары (область, ключ, значение)."""
        message = Message((TextChunk(text),), author=author)
        with as_module('tester'):
            for area, key, value in meta:
                message.meta.set(area, key, value)
            return self.acts.kernel_add_message_atomic(activity_id, message)

    def message(self, activity_id, message_id):
        feed = self.acts.kernel_get_feed_snapshot_non_atomic(activity_id)
        for item in feed.messages:
            if item.id == message_id:
                return item
        return None

    def last(self, activity_id):
        return self.acts.kernel_get_feed_snapshot_non_atomic(activity_id).messages[-1]

    @staticmethod
    def text_of(message):
        return ''.join(chunk.text for chunk in message.chunks if hasattr(chunk, 'text'))

    @staticmethod
    def meta_of(message):
        """Мета снимка сообщения парами «имя → значение» без областей."""
        return {key.name: value for key, value in message.meta}

    async def run_slotted(self, emitter_id, name='waiting', arguments=(), **slot):
        """Запустить тул, поставить ему слот у эмиттера, отпустить тело, дождаться смерти → id активности и слота."""
        activity_id = self.launch(self.kernel, emitter_id, name, arguments)
        slot_id = self.put_slot(emitter_id, activity_id, **slot)
        self.release()
        await self.wait_gone(self.kernel, activity_id)
        return activity_id, slot_id
