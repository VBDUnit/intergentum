# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пер-туловая тройка снимков (арх gui §7 «Снапшот-контракт»; ТЗ gui §4). Имена протокола носят только функции
`main.py`, которые сюда делегируют.

`launch_gui`: I-состояние — конфиг исполнения (порт, адрес, TLS, пользователи с токенами, автотокен); живое (слушатель,
сессии, контекст захвата) не едет. P — `None`: конфиг по ходу не меняется. Восстановление — **рестарт обвязки**: тело
поднимает сервер заново тем же конфигом (браузеры переподключаются тем же токеном), браузер не открывает, ссылку не
печатает. Конфига в кадре нет (снят до старта сервера) — первый старт заново по аргументам из записи активности, без
`users`: секретный аргумент в записи — заглушка, пользователи берутся из настроек. В обоих случаях тело сначала ждёт,
пока прежний сервер этого процесса отпустит порт: ядро стартует воскрешённое тело, пока старое ещё гаснет. Запись
другого запуска: окно садится на одну из её GUI-активностей, и та поднимается живым конфигом окна вместо конфига кадра
(`handlers/reseat.py`).

`ask_user`: вопрос уже в ленте — тело ждёт ответ дальше. `set_attention` и `set_my_function` повторяют запись меты
по исходным аргументам."""
from modules.gui import state
from modules.gui.handlers import reseat
from modules.gui.server.config import ServerConfig
from modules.gui.tools import ask_user, launch_gui, set_attention, set_my_function

SECRET_ARGUMENTS = ('users',)
META_TOOL_BODIES = {set_attention.NAME: set_attention.body, set_my_function.NAME: set_my_function.body}


def tool_i_state(ctx, capture, tool_activity):
    found, server = state.SERVERS.try_get(tool_activity.id)
    return server.config.to_state() if found else None


def tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def tool_restore_body(ctx, tool_activity, i_state, p_states, load_params):
    if tool_activity.tool_name == ask_user.NAME:
        arguments = dict(tool_activity.arguments)

        async def ask_again():                     # вопрос уже в ленте: тело ждёт ответ дальше, второй раз не спрашивает
            return await ask_user.body(**arguments)
        return ask_again
    body = META_TOOL_BODIES.get(tool_activity.tool_name)
    if body is not None:
        arguments = dict(tool_activity.arguments)

        async def mark_again():
            return await body(**arguments)
        return mark_again
    if tool_activity.tool_name != launch_gui.NAME:
        raise LookupError(f'модуль gui: тула «{tool_activity.tool_name}» у модуля нет — восстанавливать нечего')
    activity_id = tool_activity.id
    if i_state is not None:
        config = ServerConfig.from_state(i_state)

        async def restart():                       # место после вливания (`handlers/reseat.py`) — живой конфиг окна
            return await launch_gui.run(reseat.take_seat(activity_id) or config, fresh=False, wait_port=True)
        return restart
    arguments = {name: value for name, value in tool_activity.arguments if name not in SECRET_ARGUMENTS}

    async def again():                             # порт ждёт и он: прежний сервер ещё может гаснуть
        seat = reseat.take_seat(activity_id)
        if seat is not None:
            return await launch_gui.run(seat, fresh=False, wait_port=True)
        return await launch_gui.resume(**arguments)
    return again


__all__ = ('tool_i_state', 'tool_p_state', 'tool_restore_body')
