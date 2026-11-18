# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Рождения, удаления и смена эпохи надзора."""
from kernel.entities.activity import RoomActivity
from modules.idle_guard import state
from modules.idle_guard.handlers import feed


def on_created(payload):
    ctx = state.CTX
    activity = ctx.kernel_find_activity_atomic(payload.activity_id)
    if activity is None:
        return
    feed.note(activity.id, 'birth', payload.restored)
    if isinstance(activity, RoomActivity) and activity.root_id is not None:
        if ctx.kernel_find_activity_atomic(activity.root_id) is not None:
            feed.note(activity.root_id, 'birth', payload.restored)


def on_deleted(payload):
    feed.note(payload.activity_id, 'death')


def on_loading(payload):
    state.EPOCH.increment()
    feed.note(None, 'loading')


def on_loaded(payload):
    feed.note(None, 'loaded')


def on_generation_completed(payload):
    if payload.get('message_id') is None and not state.CTX.kernel_is_snapshot_loading_atomic():
        feed.note(payload['activity_id'], 'empty')
