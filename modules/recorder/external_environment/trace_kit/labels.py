# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Метки записей кадра снимка и сущностей (формат кадра — `docs_ru/design/design_snapshot_frame_format.md`).

Копия чисел из ядра той сборки, что писала запись: стенд рекордера сверяет её с ядром — разойтись незаметно они не
могут."""

# --- сущности (структурный слой 078) ---
META = 0x0030
BINARY_REF = 0x0040
TEXT_CHUNK = 0x0041
BINARY_INLINE = 0x0042
BINARY_FILE = 0x0043
BODY = 0x0044
MESSAGE = 0x0100

# --- мир (I-кадр) ---
FEED = 0x0101
ACTIVITY = 0x0102
LINEAGE_CARD = 0x0103
GLOBAL_VAR = 0x0105
MODULE_STATE = 0x0106
FRAME_HEADER = 0x0200
TOOL_STATE = 0x0201
NOTIFICATION = 0x0202
PROCESS = 0x0203
FACT = 0x0204
KERNEL_STATE = 0x0205
CHILD_FRAME = 0x0206

# --- изменения (P-кадр) ---
ACTIVITY_CREATED = 0x0210
ACTIVITY_REMOVED = 0x0211
MESSAGE_ADDED = 0x0212
MESSAGE_INSERTED = 0x0213
MESSAGE_REMOVED = 0x0214
MESSAGE_CHANGED = 0x0215
MESSAGE_APPENDED = 0x0216
META_SET = 0x0217
META_DELETED = 0x0218
GLOBAL_SET = 0x0219
GLOBAL_DELETED = 0x021A
PROCESS_APPEARED = 0x021B
PROCESS_DISAPPEARED = 0x021C
MESSAGE_TEXT_EXTENDED = 0x021D

NAMES = {value: name for name, value in dict(globals()).items() if name.isupper() and isinstance(value, int)}
