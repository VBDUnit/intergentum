# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Потоки и ожидания — обёртками слоя примитивов."""
from sync.threads import start_thread
from sync.primitives import Monitor


def start_worker_non_atomic(target):
    monitor = Monitor()
    thread = start_thread(target)
    return monitor, thread
