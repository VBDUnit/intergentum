# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Менеджер тулов (концепт 044; арх 044; арх 020 §2–§4; приложение к ТЗ 1.10) — публичные имена пакета."""
from kernel.tools.errors import (ExecutionAliveError, NotInToolBodyError, RestoredBodyError, ToolArgumentsError,
                                 ToolDeletingError, ToolDisabledError, ToolError, ToolFailedError, ToolInUseError,
                                 ToolNotFoundError, ToolRegistrationError)
from kernel.tools.manager import KernelToolManager
from kernel.tools.model import (ADDITIONAL_TOOLS_GROUP, CHUNKS, OUTCOME_ERROR, OUTCOME_RESULT, OUTCOME_STOPPED,
                                OUTCOME_VOID, STOP_CANCELLED, STOP_DELETED, STOP_SHUTDOWN, STOP_TIMEOUT,
                                STOP_UNLOADED, TEXT, TOOL_BODY_FINISHED_AFTER_DELETE, TOOL_FINISHED, GroupInfo,
                                RoomAgentRootCreateParameters, RoomRootCreateParameters, RoomToolChanges,
                                RoomToolInfo, RoomToolRootCreateParameters, RunningTool, SimpleToolRegistration,
                                Tool, ToolArgument, ToolChanges, ToolFinishedPayload, ToolInfo)
from kernel.tools.texts import SECRET_PLACEHOLDER, SECRET_PLACEHOLDER_MARKER, is_secret_placeholder

__all__ = (
    'KernelToolManager', 'Tool', 'ToolArgument', 'ToolChanges', 'ToolInfo', 'GroupInfo', 'RunningTool',
    'RoomRootCreateParameters', 'RoomToolRootCreateParameters', 'RoomAgentRootCreateParameters', 'RoomToolInfo',
    'RoomToolChanges',
    'SimpleToolRegistration', 'ToolFinishedPayload', 'TEXT', 'CHUNKS', 'ADDITIONAL_TOOLS_GROUP',
    'TOOL_FINISHED', 'TOOL_BODY_FINISHED_AFTER_DELETE', 'OUTCOME_RESULT', 'OUTCOME_VOID', 'OUTCOME_ERROR',
    'OUTCOME_STOPPED', 'STOP_DELETED', 'STOP_CANCELLED', 'STOP_TIMEOUT', 'STOP_UNLOADED', 'STOP_SHUTDOWN',
    'SECRET_PLACEHOLDER', 'SECRET_PLACEHOLDER_MARKER', 'is_secret_placeholder',
    'ToolError', 'ToolRegistrationError', 'ToolNotFoundError', 'ToolDeletingError',
    'ToolDisabledError', 'ToolInUseError', 'ToolArgumentsError', 'NotInToolBodyError', 'RestoredBodyError',
    'ExecutionAliveError', 'ToolFailedError',
)
