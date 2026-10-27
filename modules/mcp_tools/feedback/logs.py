# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Журнал сервера (спека MCP «Utilities → Logging»; решение архитектора по вопросу В4): строки журнала сервера —
оповещениями ядра, как журнал любой другой части системы. Своего логгера в системе нет, а оповещения ядра — то, куда
смотрит оператор.

Сервер, объявивший возможность `logging`, после рукопожатия получает `logging/setLevel` с уровнем
`[logging].level` — ниже этого уровня он строк не шлёт. Строка `notifications/message` → лимиты вида `notification`
→ оповещение `mcp_tools.server_log` с уровнем по таблице `SEVERITIES` (уровни syslog спеки → уровни ядра; выше
`error` — тоже `ERROR`: строка чужого журнала не должна значить для системы «критично»). Текст — имя сервера,
логгер и данные (строка как есть, прочее — JSON), не длиннее `[limits].max_notification_len`. `[logging].forward`
выключен — уровень серверу не шлётся, строки только считаются в лимиты.
"""
from kernel.notifications import SEVERITY_DEBUG, SEVERITY_ERROR, SEVERITY_INFO, SEVERITY_WARNING
from modules.mcp_tools.feedback import limits
from modules.mcp_tools.lib import mcpwire
from modules.mcp_tools.lib.mcpwire import jsonrpc

SET_LEVEL = 'logging/setLevel'
#: Уровни спеки (RFC 5424) → уровни оповещений ядра.
SEVERITIES = {'debug': SEVERITY_DEBUG, 'info': SEVERITY_INFO, 'notice': SEVERITY_INFO, 'warning': SEVERITY_WARNING,
              'error': SEVERITY_ERROR, 'critical': SEVERITY_ERROR, 'alert': SEVERITY_ERROR,
              'emergency': SEVERITY_ERROR}


async def set_level_async(connection):
    """После рукопожатия: уровень журнала серверу, если он ведёт журнал и пересылка включена. Отказ сервера — не
    повод не работать: строки придут его уровнем по умолчанию."""
    settings = connection.settings.logging
    if not settings.forward or not connection.info.supports('logging'):
        return None
    try:
        await connection.request_async(SET_LEVEL, {'level': settings.level},
                                       timeout=connection.settings.protocol.request_timeout_sec)
    except (mcpwire.RemoteError, mcpwire.McpWireError):
        pass
    return None


def on_log(connection, notification):
    """Обработчик `notifications/message`."""
    params = notification.params if isinstance(notification.params, dict) else {}
    data = params.get('data')
    text = data if isinstance(data, str) else jsonrpc.encode_json(data).decode('utf-8')
    try:
        connection.limiter.check(limits.NOTIFICATION, len(text), connection.settings.limits.max_notification_len)
    except limits.Refused:
        return None                                 # превышение уже доложено лимитами
    if not connection.settings.logging.forward:
        return None
    level = params.get('level')
    severity = SEVERITIES.get(level if isinstance(level, str) else '', SEVERITY_INFO)
    logger = params.get('logger')
    source = f'{connection.server.name!r}' + (f' [{logger}]' if isinstance(logger, str) and logger else '')
    connection.ctx.kernel_notify_atomic(severity, 'mcp_tools.server_log', f'сервер MCP {source}: {text}')
    return None
