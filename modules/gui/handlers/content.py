# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Смена анализаторов меняет только ревизию представления, без обхода чанков."""
from modules.gui import state


def on_effectors_changed(payload):
    for server in state.SERVERS.values_snapshot():
        server.content_detection.invalidate()
