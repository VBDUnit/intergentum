# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Проверка поколением — только отдельными дверями cas_."""


def kernel_append_chunk_atomic(activity_id, message_id, chunk):
    return None


def kernel_cas_append_chunk_atomic(expected_generation, activity_id, message_id, chunk):
    return None


def _cas(target, expected, run):
    return run()
