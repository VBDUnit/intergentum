# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тело воскрешённой из снимка активности тула навыков — рестарт с аргументами записи (снапшот-контракт РЕСТАРТ).
Дублей рестарт не плодит: права пачки пишутся `upsert` с теми же метками, `load_skill_for` видит методичку в ленте
цели и отвечает «уже умеет»."""


def _bodies():
    from modules.skills.tools import authoring, listing, load
    return {descriptor['name']: body for descriptor, body in load.TOOLS + listing.TOOLS + authoring.TOOLS}


def body(tool_activity):
    function = _bodies()[tool_activity.tool_name]
    arguments = dict(tool_activity.arguments)

    async def restarted():
        return await function(**arguments)
    return restarted
