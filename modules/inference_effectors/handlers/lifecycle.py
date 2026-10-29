# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""«Все модули загружены»: подписка на публичные события инференса (в `init` чужие функции не зовут)."""
from modules.inference_effectors import state
from modules.inference_effectors.handlers import inference_events

EMITS = ()


def on_all_modules_loaded(payload):
    ctx = state.CTX
    if ctx is not None and not state.INFERENCE_SUBSCRIPTIONS:
        state.INFERENCE_SUBSCRIPTIONS = inference_events.subscribe(ctx)
    return None
