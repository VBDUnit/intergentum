# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Голые примитивы: поток стартует с пустым контекстом."""
import threading  # НАРУШЕНИЕ
import asyncio


def start_worker_non_atomic(target):
    lock = asyncio.Lock()  # НАРУШЕНИЕ
    thread = threading.Thread(target=target)  # НАРУШЕНИЕ
    return lock, thread
