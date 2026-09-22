# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""JSON внутри системы там, где чужого протокола нет."""
import json  # НАРУШЕНИЕ


def save_state_non_atomic(state):
    return json.dumps(state)
