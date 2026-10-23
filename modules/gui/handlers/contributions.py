# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""«Все модули загружены» (асинхронно): скан `.gui` всех модулей — набор вкладов приходит один раз (горячей загрузки
модулей нет). Реестр подменяется целиком одним присваиванием: читатель видит либо прежний, либо новый."""
from modules.gui import state
from modules.gui.contributions.scan import Scanner


async def on_all_modules_loaded(payload):
    state.CONTRIBUTIONS = await Scanner(state.CTX).scan()
