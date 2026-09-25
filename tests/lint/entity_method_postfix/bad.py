# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные методы живой сущности без классового постфикса."""


class Message:
    def chunks(self):  # НАРУШЕНИЕ
        return ()

    def append_chunk(self, chunk):  # НАРУШЕНИЕ
        return None

    async def read(self, offset, size):  # НАРУШЕНИЕ
        return None

    def append_chunk_atomic(self, chunk):
        return None
