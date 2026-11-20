# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тело воскрешённой из снимка активности тула навыков — рестарт с аргументами записи (снапшот-контракт РЕСТАРТ).
Права пачки пишутся `upsert` с теми же метками, готовая методичка сверяется с лентой цели. При рестарте динамического
навыка поставщик вызывается заново и применяется та же настройка повторной выдачи, что при обычной загрузке."""


def _bodies():
    from modules.skills.tools import authoring, listing, load
    return {descriptor['name']: body for descriptor, body in load.TOOLS + listing.TOOLS + authoring.TOOLS}


def body(tool_activity):
    function = _bodies()[tool_activity.tool_name]
    arguments = dict(tool_activity.arguments)

    async def restarted():
        return await function(**arguments)
    return restarted
