# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настройки на ходу (арх 060 «Настройки на ходу»; ТЗ модуля net §6.3): файл настроек `net` изменился — новые числа
идут новым ресурсам (их приносят обёртки открывающих актов из `state.SETTINGS`), живые слушатели и соединения
доживают со своими. Невалидные значения не принимаются: прежние остаются, оператору — предупреждение."""
from kernel.notifications import SEVERITY_WARNING
from modules.net import schema, state

MODULE = 'net'
#: Обработчик ничего не порождает (принятие настроек — дверь контекста, без событий).
EMITS = ()


async def on_settings_changed(payload):
    ctx = state.CTX
    if ctx is None or payload.module != MODULE:
        return None
    try:
        settings = schema.check(payload.validated(schema.NetSettings))
    except (TypeError, ValueError) as error:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'net.settings_rejected',
                                 f'новые настройки net не приняты, действуют прежние: {error}')
        return None
    ctx.kernel_accept_module_settings_atomic(payload.values)
    state.SETTINGS = settings
    return None
