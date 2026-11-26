# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Приём живых вложений ленты. Синхронно отбираем ссылки, запись делает задача получившего сервера."""
from kernel.activities import FEED_REMOVED, MESSAGE_ADDED_EVENTS, MessageChangePayload
from kernel.activities import added_messages, feed_changes
from kernel.activities.model import MetaChangePayload
from kernel.entities.chunks import BinaryChunk
from kernel.entities.meta import AREA_SEMILOCAL

from modules.gui import state
from modules.gui.server.calls import ANSWER_KEY


def _incoming(activity_id, message):
    found, server = state.SERVERS.try_get(activity_id)
    if not found or not server.is_alive() or message.author == activity_id:
        return
    # Служебный слот вызова GUI (в т.ч. read_binary_file). Метка стоит до запуска тела,
    # даже если тот ответил до того, как Calls успел зарегистрировать ожидание.
    if message.meta.try_get(AREA_SEMILOCAL, ANSWER_KEY)[1] is True:
        return
    chunks = tuple(chunk for chunk in message.chunks_non_atomic() if isinstance(chunk, BinaryChunk))
    if chunks and not state.CTX.kernel_is_snapshot_loading_atomic():
        _, workspace = state.CTX.kernel_global_try_get_atomic('working_dir')
        server.attachments.enqueue(message.id, chunks, workspace)


def on_feed_event(payload):
    if isinstance(payload, MetaChangePayload) or isinstance(payload, MessageChangePayload) and not payload.data_changed:
        return
    if payload.event in MESSAGE_ADDED_EVENTS and not isinstance(payload, MessageChangePayload):
        for activity_id, message in added_messages(payload):
            _incoming(activity_id, message)
        return
    for activity_id, change in feed_changes(payload):
        if change.kind == FEED_REMOVED:
            found, server = state.SERVERS.try_get(activity_id)
            if found:
                server.attachments.forget(change.message_id)
        else:
            _incoming(activity_id, change.message)
