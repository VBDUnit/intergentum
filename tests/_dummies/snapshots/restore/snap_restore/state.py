# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля-восстановителя и журнал: что пришло в функции восстановления, какие тела запустились, что видели
подписки на события загрузки."""

CTX = None
#: Состояние модуля: счётчик (I) и список добавок (P) — `restore_state` складывает I и хвост P по порядку.
COUNT = 0
LOG = []
#: Вызовы `restore_state`: (i_state, кортеж p_state_list, параметры загрузки, под замком ли, флаг «идёт загрузка»).
RESTORE_CALLS = []
#: Вызовы `restore_tool_state`: (id активности, имя тула, i_state, кортеж p_states, под замком ли, флаг загрузки).
TOOL_RESTORE_CALLS = []
#: Запуски тел: (id активности, имя тула, вид тела, флаг «идёт загрузка» внутри тела, монотонные секунды старта).
BODY_RUNS = []
#: Отдавать ли функцию-проверку заново по событию «восстанавливается инструментальная активность».
GIVE_CHECK = True
CHECK_CALLS = []
#: Нагрузки событий загрузки: «началась», «кончилась»; нагрузки «после создания активности» (id, restored, флаг
#: загрузки в синхронном обработчике).
LOADING = []
LOADED = []
CREATED = []
#: Что отдавать как состояние тула в I (`None` — состояния нет).
TOOL_I_VALUE = {'step': 1}
#: Подмена ответа `restore_tool_state` (не `None` — отдать это вместо тела; тесты негодного тела).
BODY_OVERRIDE = None


def reset():
    global COUNT, GIVE_CHECK, TOOL_I_VALUE, BODY_OVERRIDE
    COUNT = 0
    GIVE_CHECK = True
    TOOL_I_VALUE = {'step': 1}
    BODY_OVERRIDE = None
    for log in (LOG, RESTORE_CALLS, TOOL_RESTORE_CALLS, BODY_RUNS, CHECK_CALLS, LOADING, LOADED, CREATED):
        log.clear()
