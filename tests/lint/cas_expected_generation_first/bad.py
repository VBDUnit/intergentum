# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""CAS-операции без ожидаемого поколения первым параметром."""


def kernel_cas_add_message_atomic(activity_id, message, expected_generation):  # НАРУШЕНИЕ
    return None


class Message:
    def cas_remove_atomic(self):  # НАРУШЕНИЕ
        return None

    def cas_append_chunk_atomic(self, chunk, expected_generation):  # НАРУШЕНИЕ
        return None
