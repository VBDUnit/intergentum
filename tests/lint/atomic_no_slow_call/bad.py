# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Атомарная зовёт долгую — лок держится всё это время."""
from kernel.lock import atomic_operation


@atomic_operation('kernel_add_chunk_atomic')
def kernel_add_chunk_atomic(store):
    body = kernel_read_block_non_atomic(store)  # НАРУШЕНИЕ
    return body
