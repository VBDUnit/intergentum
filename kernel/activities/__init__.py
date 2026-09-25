# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Менеджер активностей и лент (040 §3; 020; 030 §1, §3, §5): одна точка импорта модели, ошибок и менеджера."""
from kernel.activities.errors import (ActivityError, ActivityNotFoundError, ActivityParamsError, ChunkNotFoundError,
                                      FeedRangeError, IsolationNotSupportedError, MessageNotFoundError, MetaModeError,
                                      RootActivityError)
from kernel.activities.manager import DELETE_ROOM_DEADLINE, ITERATIVE_BATCH, KernelActivityManager
from kernel.entities.predicates import PredicateError
from kernel.activities.model import (KEEP_META, MERGE_KEEP, MERGE_OVERWRITE, MERGE_SILENT, MERGE_STRICT, META_MODES,
                                     PUBLIC_REPLACE_REST_MERGE, REPLACE_ALL, ActivityDeletePayload, ActivityPayload,
                                     MessageChangePayload, MessagePayload, MessagesPayload, MetaMergeReport,
                                     format_first_message, format_tool_call)

__all__ = [
    'KernelActivityManager', 'DELETE_ROOM_DEADLINE', 'ITERATIVE_BATCH',
    'REPLACE_ALL', 'MERGE_OVERWRITE', 'MERGE_KEEP', 'MERGE_STRICT', 'PUBLIC_REPLACE_REST_MERGE', 'MERGE_SILENT',
    'KEEP_META', 'META_MODES', 'MetaMergeReport', 'MessagePayload', 'MessagesPayload', 'MessageChangePayload',
    'ActivityPayload', 'ActivityDeletePayload', 'format_tool_call', 'format_first_message',
    'ActivityError', 'ActivityNotFoundError', 'MessageNotFoundError', 'RootActivityError', 'IsolationNotSupportedError',
    'FeedRangeError', 'ChunkNotFoundError', 'MetaModeError', 'ActivityParamsError', 'PredicateError',
]
