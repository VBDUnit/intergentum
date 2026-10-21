# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Менеджер активностей и лент (040 §3; 020; 030 §1, §3, §5): одна точка импорта модели, ошибок и менеджера."""
from kernel.activities.errors import (ActivityError, ActivityNotFoundError, ActivityParamsError, ChunkNotFoundError,
                                      FeedRangeError, IsolationNotSupportedError, MessageGenerationMismatchError,
                                      MessageNotFoundError, MetaModeError, RootActivityError)
from kernel.activities.manager import (ACTIVITY_DELETED_EVENT, DELETE_ROOM_DEADLINE, ITERATIVE_BATCH, MESSAGE_ADDED_EVENTS,
                                       MESSAGE_CHANGED_EVENTS, feed_changes,
                                       KernelActivityManager)
from kernel.entities.predicates import PredicateError
from kernel.activities.model import (KEEP_META, MERGE_KEEP, MERGE_OVERWRITE, MERGE_SILENT, MERGE_STRICT, META_MODES,
                                     PUBLIC_REPLACE_REST_MERGE, REPLACE_ALL, CONTENT_COMPARISON, ActivityDeletePayload,
                                     ActivityPayload, ContentComparison,
                                     MessageChangePayload, MessagePayload, MessagesPayload, MetaMergeReport,
                                     FEED_CHANGE_KINDS, FEED_EDITED, FEED_INSERTED, FEED_REMOVED, FeedChange,
                                     added_messages, first_message_parts)

__all__ = [
    'KernelActivityManager', 'DELETE_ROOM_DEADLINE', 'ITERATIVE_BATCH', 'MESSAGE_ADDED_EVENTS', 'ACTIVITY_DELETED_EVENT',
    'added_messages', 'MESSAGE_CHANGED_EVENTS', 'feed_changes', 'FeedChange', 'FEED_EDITED', 'FEED_REMOVED',
    'FEED_INSERTED', 'FEED_CHANGE_KINDS',
    'REPLACE_ALL', 'MERGE_OVERWRITE', 'MERGE_KEEP', 'MERGE_STRICT', 'PUBLIC_REPLACE_REST_MERGE', 'MERGE_SILENT',
    'KEEP_META', 'META_MODES', 'CONTENT_COMPARISON', 'ContentComparison', 'MetaMergeReport', 'MessagePayload', 'MessagesPayload', 'MessageChangePayload',
    'ActivityPayload', 'ActivityDeletePayload', 'first_message_parts',
    'ActivityError', 'ActivityNotFoundError', 'MessageNotFoundError', 'RootActivityError', 'IsolationNotSupportedError',
    'FeedRangeError', 'ChunkNotFoundError', 'MetaModeError', 'ActivityParamsError', 'PredicateError',
    'MessageGenerationMismatchError',
]
