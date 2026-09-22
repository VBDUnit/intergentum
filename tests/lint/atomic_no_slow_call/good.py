# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Долгое остаётся снаружи: атомарная берёт готовое."""
from kernel.lock import atomic_operation


@atomic_operation('kernel_add_chunk_atomic')
def kernel_add_chunk_atomic(store, body):
    return store.put(body)
