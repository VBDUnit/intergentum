# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Корневые папки клиента — `roots/list` (спека MCP «Client Features → Roots»; решение Р8): какие папки серверу можно
считать своим рабочим пространством.

Список — настройка `[roots].paths`; пусто — одна папка из глобальной переменной `working_dir` (рабочая папка
системы). Виртуальные диски наружу не отдаются: серверу — только настоящие пути. Изменились настройки — серверам
уходит `notifications/roots/list_changed` (обработчик настроек на ходу).
"""
import os

from modules.mcp_tools.lib.mcpwire import urls

WORKING_DIR_VARIABLE = 'working_dir'


def paths(ctx, settings):
    if settings.roots.paths:
        return list(settings.roots.paths)
    found, value = ctx.kernel_global_try_get_atomic(WORKING_DIR_VARIABLE)
    return [value] if found and isinstance(value, str) and value else []


def roots(ctx, settings):
    return [{'uri': urls.file_uri(path), 'name': os.path.basename(path.rstrip('/\\')) or path}
            for path in paths(ctx, settings)]


async def on_list_roots(connection, request):
    """Обработчик запроса `roots/list` → `{roots: [{uri, name}]}` по текущим настройкам модуля."""
    from modules.mcp_tools import state
    return {'roots': roots(connection.ctx, state.SETTINGS)}
