# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Живые транспорта. Права и вызовы хранятся в лентах."""

from sync import AsyncManualResetEvent, Atomic, ConcurrentDict

CTX = None
SETTINGS = None
OVERRIDE = None
SUBSCRIPTIONS = ()
STDIO_READY = AsyncManualResetEvent('корень MCP готов')
SERVERS = ConcurrentDict('серверы MCP')
PACKETS = ConcurrentDict('выходные строки MCP для bootstrap')
RESTORE_STDIO = Atomic(None)
PAUSE_GENERATION = Atomic(0)
SNAPSHOT_GENERATION = Atomic(0)
