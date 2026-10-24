# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Проверка поколением необязательным параметром — вне семейства cas_."""


def kernel_append_chunk_atomic(activity_id, message_id, chunk, *, expected_generation=None):  # НАРУШЕНИЕ
    return None


class Message:
    def remove_atomic(self, expected_generation=None):  # НАРУШЕНИЕ
        return None
