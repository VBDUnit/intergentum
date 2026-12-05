# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Короткие факты о ленте. Анализ текста выполняется задачей сканера."""
from kernel.activities import FEED_EDITED, FEED_INSERTED, FEED_REMOVED, added_messages, feed_changes
from kernel.activities.model import MessageChangePayload, MetaChangePayload
from kernel.entities.activity import AgentActivity, RoomActivity
from kernel.entities.identifiers import AgentActivityId, RoomId
from kernel.events import HandlerResult
from modules.idle_guard import observe, state


def agent_of(activity_id):
    if isinstance(activity_id, AgentActivityId):
        return activity_id
    if isinstance(activity_id, RoomId):
        room = state.CTX.kernel_find_activity_atomic(activity_id)
        if isinstance(room, RoomActivity) and isinstance(room.root_id, AgentActivityId):
            if isinstance(state.CTX.kernel_find_activity_atomic(room.root_id), AgentActivity):
                return room.root_id
    return None


def note(agent_id, kind, message_id=None, anchor=None):
    stamp = state.CTX.kernel_get_coarse_time_atomic().work
    state.EVENTS.enqueue((state.EPOCH.get(), kind, agent_id, message_id, anchor, stamp))


def _arrival(activity_id, message, anchor):
    agent = agent_of(activity_id)
    if (agent is None or state.WRITES.contains(message)
            or message.author is None and message.meta.find_visible('inference.from')[1] == 'idle_guard'):
        return
    if message.author == agent and message.meta.find_visible('inference.author_override')[1] in (None, agent.value):
        if message.meta.find_visible(state.STREAM)[1] is True:
            note(agent, 'stream', message.id, anchor)
        elif message.chunk_count_non_atomic():
            note(agent, 'turn', message.id, anchor)
    elif message.chunk_count_non_atomic() and message.meta.find_visible('type')[1] not in ('tool',):
        note(agent, 'foreign', message.id)


def on_added(payload):
    if state.CTX.kernel_is_snapshot_loading_atomic() or isinstance(payload, MessageChangePayload):
        return
    for activity_id, message in added_messages(payload):
        _arrival(activity_id, message, getattr(payload, 'anchor_id', None))


def on_changed(payload):
    if isinstance(payload, MetaChangePayload) or state.CTX.kernel_is_snapshot_loading_atomic():
        return
    if isinstance(payload, MessageChangePayload) and not (
        any(change.name == state.STREAM and change.old is True and change.new is False
            for change in payload.meta_changes)
        or (payload.data_changed and payload.message is not None and
            payload.message.meta.find_visible('answer')[1] is True)
    ):
        return
    for activity_id, change in feed_changes(payload):
        if change.kind == FEED_INSERTED:
            _arrival(activity_id, change.message, change.anchor_id)
        elif change.kind == FEED_EDITED and isinstance(payload, MessageChangePayload):
            agent = agent_of(activity_id)
            if agent is None:
                continue
            message = change.message
            if message.meta.find_visible('answer')[1] is True and message.chunk_count_non_atomic():
                note(agent, 'slot_filled', message.id)
            elif message.author == agent and message.meta.find_visible(state.STREAM)[1] is False:
                kind = 'broken_turn' if message.meta.find_visible(state.INTERRUPTED)[1] else 'turn'
                note(agent, kind, message.id)
        elif change.kind == FEED_REMOVED:
            agent = agent_of(activity_id)
            if agent is not None:
                note(agent, 'removed', change.message_id)


def before_publication(payload):
    found, intent = state.WRITES.try_get(payload.message)
    if not found:
        return None
    ctx = state.CTX
    activity = ctx.kernel_find_activity_atomic(payload.activity_id)
    if (intent.epoch != state.EPOCH.get() or ctx.kernel_is_snapshot_loading_atomic() or ctx.kernel_is_world_paused_atomic()
            or not isinstance(activity, AgentActivity) or activity.meta.find_visible(state.EXPECTED)[1] is True
            or activity.meta.is_in_scope('global', state.DISABLE)
            or activity.meta.find_visible(state.PHASE)[1] is not None):
        return HandlerResult.veto('состояние изменилось до публикации сообщения стража')
    if intent.leaf and ctx.kernel_get_descendants_atomic(activity.id):
        return HandlerResult.veto('появились потомки до публикации сообщения стража')
    if (any(not source.current(ctx, publishing=True) for source in intent.sources)
            or any(ctx.kernel_find_activity_atomic(target) is not None for target in intent.departed)):
        return HandlerResult.veto('подтверждение изменилось до публикации сообщения стража')
    for target_id in intent.missing:
        target = ctx.kernel_find_activity_atomic(target_id)
        if target is not None and target.room_id == activity.room_id:
            return HandlerResult.veto('адресат появился до публикации уточнения стража')
    if observe.finish_task_denied(ctx, activity.id):
        return HandlerResult.veto('у адресата нет права на finish_task')
    return None
