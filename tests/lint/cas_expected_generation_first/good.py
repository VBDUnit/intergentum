# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""CAS-операции: ожидаемое поколение — первым."""


def kernel_cas_add_message_atomic(expected_generation, activity_id, message):
    return None


class Message:
    def cas_remove_atomic(self, expected_generation):
        return None

    def append_chunk_atomic(self, chunk):
        return None
