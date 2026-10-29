# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""«Все модули загружены» (решение архитектора 29.10, вопрос 2: в `init` к соседям не обращаются): модуля сжатия нет
— WARNING `autocompress.no_compress_module` и пассивный режим (мониторим, жать нечем); запуск тикера."""
from kernel.notifications import SEVERITY_WARNING
from modules.autocompress import monitor, state, trigger

EMITS = ()


def on_all_modules_loaded(payload):
    ctx = state.CTX
    if ctx is None or state.TICKER is not None:
        return None
    state.COMPRESS_PRESENT = trigger.compress_callable(ctx)
    if not state.COMPRESS_PRESENT:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'autocompress.no_compress_module',
                                 'модуля сжатия нет (или у него нет compress_feed): ленты меряются, но не сжимаются')
    state.TICKER = ctx.kernel_spawn_task_non_atomic(monitor.run_async, name='autocompress: тикер')
    return None
