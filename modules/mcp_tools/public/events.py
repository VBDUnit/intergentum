# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Инвалидация каталога настроек после изменения состава аватаров."""
from kernel.modules import FUNCTION_ATOMIC
from kernel.notifications import SEVERITY_WARNING
from modules.mcp_tools import state


def catalog_changed(ctx):
    for handler in state.CATALOG_HANDLERS.snapshot():
        try:
            handler('mcp_tools')
        except Exception as error:
            ctx.kernel_notify_atomic(SEVERITY_WARNING, 'mcp_tools.public_event_handler_failed',
                                     f'settings_catalog_changed: {type(error).__name__}: {error}')


def subscribe(handler):
    if not callable(handler):
        raise TypeError('settings_catalog_changed requires a callable')
    state.CATALOG_HANDLERS.append(handler)


def unsubscribe(handler):
    return state.CATALOG_HANDLERS.remove_first_where(lambda item: item is handler)[0]


FUNCTIONS = (
    ('subscribe_settings_catalog_changed_event_atomic', subscribe, FUNCTION_ATOMIC,
     'Подписаться на изменение каталога настроек (обработчик получает имя модуля).'),
    ('unsubscribe_settings_catalog_changed_event_atomic', unsubscribe, FUNCTION_ATOMIC,
     'Отписать тот же обработчик изменения каталога настроек.'),
)
