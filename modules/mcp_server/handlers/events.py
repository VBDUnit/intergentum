# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""События штатной пересылки, паузы и загрузки снимка."""

from kernel.activities import ACTIVITY_DELETED_EVENT, MESSAGE_CHANGED_EVENTS, feed_changes
from kernel.entities.activity import RoomActivity
from kernel.entities.predicates import COND_EQUALS, MessagePredicate, SearchOptions
from kernel.events import FORM_SYNC, HandlerResult
from kernel.globals import WORLD_PAUSED
from kernel.snapshots import LOAD_REPLACE, SNAPSHOT_LOADING, TOOL_ACTIVITY_RESTORING
from kernel.tools.model import OUTCOME_ERROR, OUTCOME_STOPPED, TOOL_FINISHED

from modules.mcp_server import config, feed, state
from modules.mcp_server.public import stdio


def on_feed_changed(payload):
    for owner, change in feed_changes(payload):
        found, server = state.SERVERS.try_get(owner)
        if found:
            server.feed.changed(change)


def on_tool_finished(payload):
    activity = state.CTX.kernel_find_activity_atomic(payload.activity_id)
    if activity is None or payload.outcome not in (OUTCOME_ERROR, OUTCOME_STOPPED):
        return
    found, server = state.SERVERS.try_get(activity.emitter_id)
    if found:
        server.feed.finished(activity.id, payload.error_text or 'Tool execution stopped')


def on_activity_deleted(payload):
    found, server = state.SERVERS.try_get(payload.emitter_id)
    if found:
        server.feed.wake(payload.activity_id)


def on_pause(_payload):
    state.PAUSE_GENERATION.increment()
    for _, server in state.SERVERS.snapshot():
        server.feed.wake_pending()


def before_create(payload):
    found, server = state.SERVERS.try_get(payload.emitter_id)
    if found and (state.CTX.kernel_is_world_paused_atomic() or server.feed.insertion_interrupted()):
        return HandlerResult.veto('External request interrupted')
    return None


def on_snapshot_loading(payload):
    if payload.mode != LOAD_REPLACE:
        return
    state.SNAPSHOT_GENERATION.increment()
    found, server = state.SERVERS.try_get(stdio.root())
    if found:
        session = server.sessions[None]
        state.RESTORE_STDIO.set((session.version, session.ready, tuple(key for key, _ in session.pending.snapshot())))


async def aborted():
    return 'External MCP request was interrupted by snapshot loading.'


async def refuse_restored_room():
    return False


def on_restoring(payload):
    ctx = state.CTX
    activity = ctx.kernel_find_activity_atomic(payload.activity_id)
    if activity is None or activity.emitter_id is None:
        return None
    parent = ctx.kernel_find_activity_atomic(activity.emitter_id)
    child = activity
    if isinstance(parent, RoomActivity) and activity.is_root and parent.emitter_id is not None:
        child = parent
        parent = ctx.kernel_find_activity_atomic(parent.emitter_id)
    if getattr(parent, 'tool_name', None) != config.NAME:
        return None
    slot = MessagePredicate(author=child.id, meta_key=feed.ANSWER, meta_condition=COND_EQUALS, meta_value=True)
    if ctx.kernel_find_message_ascending_atomic(parent.id, slot, SearchOptions(stop_at_start=True)) is None:
        return None
    if isinstance(activity, RoomActivity):
        return HandlerResult.substitute(launch_check=refuse_restored_room)
    return HandlerResult.substitute(body=aborted)


def subscriptions(ctx):
    specs = (('all_modules_loaded_atomic', stdio.install, FORM_SYNC),
             (WORLD_PAUSED, on_pause, FORM_SYNC),
             ('before_kernel_create_tool_activity_atomic', before_create, FORM_SYNC),
             ('before_kernel_create_agent_room_atomic', before_create, FORM_SYNC),
             ('before_kernel_create_tool_room_atomic', before_create, FORM_SYNC),
             (SNAPSHOT_LOADING, on_snapshot_loading, FORM_SYNC),
             (TOOL_ACTIVITY_RESTORING, on_restoring, FORM_SYNC),
             (TOOL_FINISHED, on_tool_finished, FORM_SYNC),
             (ACTIVITY_DELETED_EVENT, on_activity_deleted, FORM_SYNC))
    specs += tuple((event, on_feed_changed, FORM_SYNC) for event in MESSAGE_CHANGED_EVENTS)
    return tuple(ctx.kernel_subscribe_atomic(event, handler, form) for event, handler, form in specs)
