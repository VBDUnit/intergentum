# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Запись доставленных пользователю вложений от имени получившего GUI, независимо от окон."""
import asyncio
import errno
import re

from kernel.acts.errors import ActRefusedError, ActVetoedError, TalonError
from kernel.blocks.errors import BlockError
from kernel.modules import FUNCTION_ASYNC
from kernel.modules.errors import ModuleError
from kernel.notifications import SEVERITY_WARNING
from sync.async_floor import AsyncManualResetEvent
from sync.collections_concurrent import ConcurrentQueue

FOLDER = 'forward_attachments'
FILES = 'files'
MKDIR = 'create_directory_pf_async'
WRITE = 'write_binary_file_pf_async'
BAD_NAME = re.compile(r'[<>:"/\\|?*{}\x00-\x1f]|^\.|[. ]$')
DEVICE_NAME = re.compile(r'^(?:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])(?:\.|$)', re.IGNORECASE)
RETRIES = 128


def _filename(chunk):
    name = chunk.visible_name
    if BAD_NAME.search(name) or DEVICE_NAME.search(name) or len(name.encode('utf-8')) > 220:
        extension = chunk.extension if re.fullmatch(r'[a-zA-Z0-9]{1,16}', chunk.extension) else 'bin'
        return f'{chunk.id.value.split("__", 1)[0]}.{extension}'
    return name


class IncomingAttachments:
    def __init__(self, ctx, activity_id, alive, settings):
        self._ctx = ctx
        self._activity_id = activity_id
        self._alive = alive
        self._settings = settings
        self._loop = asyncio.get_running_loop()
        self._wake = AsyncManualResetEvent(name='gui-incoming-attachments')
        self._queue = ConcurrentQueue(name='gui-incoming-attachments')
        # Изменяется только синхронными обработчиками под замком ядра.
        self._seen = {}

    def enqueue(self, message_id, chunks, workspace):
        seen = self._seen.setdefault(message_id, set())
        dropped = 0
        for chunk in chunks:
            if chunk.id in seen:
                continue
            if self._queue.size() >= self._settings.attachments.pending_limit:
                dropped += 1
                continue
            seen.add(chunk.id)
            self._queue.enqueue((message_id, chunk, workspace))
        if dropped:
            self._ctx.kernel_notify_atomic(SEVERITY_WARNING, 'gui.attachment_queue_full',
                                           {'activity': self._activity_id.value, 'message': message_id.value,
                                            'dropped': dropped})
        self._wake.set_from_thread(self._loop)

    def forget(self, message_id):
        self._seen.pop(message_id, None)

    def stop(self):
        self._queue.clear()
        self._wake.set()

    async def run(self):
        while self._alive():
            self._wake.clear()
            if not self._queue.size():
                await self._wake.wait(self._alive)
                continue
            await self._ctx.kernel_wait_world_resumed_async()
            if not self._alive():
                return
            found, job = self._queue.try_dequeue()
            if not found:
                continue
            message_id, chunk, workspace = job
            try:
                await self._save(chunk, workspace)
            except (OSError, ValueError, BlockError, ModuleError, ActRefusedError, ActVetoedError, TalonError) as error:
                self._ctx.kernel_notify_atomic(SEVERITY_WARNING, 'gui.attachment_save_failed',
                                               {'activity': self._activity_id.value, 'message': message_id.value,
                                                'name': chunk.visible_name, 'reason': str(error)})

    async def _save(self, chunk, workspace):
        ctx = self._ctx
        if not workspace:
            raise FileNotFoundError('the working directory is unavailable')
        if not ctx.kernel_module_exists_atomic(FILES):
            raise FileNotFoundError('the files module is unavailable')
        functions = {item.name: item.function_class for item in ctx.kernel_get_module_public_functions_atomic(FILES)}
        if functions.get(MKDIR) != FUNCTION_ASYNC or functions.get(WRITE) != FUNCTION_ASYNC:
            raise OSError(errno.ENOSYS, 'the files module has no attachment write functions')
        await ctx.kernel_call_module_function_async(FILES, MKDIR, FOLDER, base=workspace)
        name = _filename(chunk)
        stem, dot, extension = name.rpartition('.')
        for index in range(1, RETRIES + 1):
            candidate = name if index == 1 else f'{stem} ({index}){dot}{extension}'
            try:
                await ctx.kernel_call_module_function_async(FILES, WRITE, chunk, f'{FOLDER}/{candidate}',
                                                            False, base=workspace)
                return
            except FileExistsError:
                continue
        raise FileExistsError(errno.EEXIST, 'all candidate names are taken', name)
