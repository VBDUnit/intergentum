# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Физика ожидания (сон, дедлайн кванта) — своя у примитива; сведения о мире — у поставщика."""
import time

from sync.world import World


def wait_quantum(world, quantum):
    if not isinstance(world, World):
        raise TypeError('world — World')
    stop_at = time.monotonic() + quantum
    while time.monotonic() < stop_at:
        time.sleep(0)
    return world.pid(), world.monotonic(), world.process_alive(world.pid())
