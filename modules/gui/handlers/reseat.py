# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пересадка окна на GUI-активность записи другого запуска (письмо рекордера 03.11, решения владельца 03.11–04.11).

Загрузка снимка с замещением (`replace`) меняет мир целиком: нынешние GUI-активности удаляются, приезжают те, что в
кадре, и тело каждой поднимает сервер заново конфигом из кадра (`snapshot.py`). У записи этого же запуска конфиг тот
же. У записи другого запуска (система перезапускалась) в кадре чужие токены — окно со своим токеном не пустят.

Поэтому:
- **в начале вливания** (`snapshot_loading_atomic`, под замком) gui запоминает конфиги своих живых серверов по портам:
  старые тела ещё не отменены, все живые серверы на месте;
- **в конце вливания** (`snapshot_loaded_atomic`, под замком) — выбирает на каждый живой порт GUI-активность
  загруженного мира: с тем же портом, иначе первую по порядку (активность главной комнаты раньше, ближе к корню
  раньше, затем по id); выбранной — место (`state.SEATS`): живой конфиг целиком (порт, адрес, TLS, пользователи,
  токен);
- **тело воскрешённой GUI-активности** (запускается после вливания) берёт своё место, если есть, вместо конфига кадра.

Окно переподключается тем же токеном (сервер на порту на время рестарта гаснет, как и при перемотке в своём запуске) и
в `hello` узнаёт новую GUI-активность и комнату. Загрузка с добавлением (`add`) живой мир не удаляет — пересаживать
некого. В записи нет GUI-активности — окну садиться некуда; в такую запись не пускает модуль записи (решение
владельца 04.11)."""
from kernel.snapshots import LOAD_REPLACE

from modules.gui import state

NAME = 'launch_gui'


def on_snapshot_loading(payload):
    """Начало вливания: живые серверы этого процесса — порт → конфиг (замещение) или ничего (добавление)."""
    live = {port: server.config for port, server in state.PORTS.snapshot()} if payload.mode == LOAD_REPLACE else {}
    state.RESEAT_LIVE.set(live)
    state.SEATS.clear()


def on_snapshot_loaded(payload):
    """Конец вливания: на каждый живой порт — GUI-активность загруженного мира и место ей."""
    live = state.RESEAT_LIVE.exchange({})
    if payload.mode != LOAD_REPLACE or not live:
        return
    taken = set()
    candidates = _candidates()
    for port in sorted(live):
        chosen = next((activity_id for activity_id, own in candidates if own == port and activity_id not in taken),
                      None)
        if chosen is None:
            chosen = next((activity_id for activity_id, _own in candidates if activity_id not in taken), None)
        if chosen is None:
            return
        taken.add(chosen)
        state.SEATS.set(chosen, live[port])


def take_seat(activity_id):
    """Место GUI-активности после вливания (живой конфиг) или `None` — тело берёт его один раз."""
    found, config = state.SEATS.try_remove(activity_id)
    return config if found else None


def _candidates():
    """GUI-активности загруженного мира по порядку выбора → `[(id, порт из аргументов или None)]`."""
    ctx = state.CTX
    main = ctx.kernel_get_main_room_atomic()
    out = []
    for activity_id in ctx.kernel_get_activities_of_tool_atomic(NAME):
        activity = ctx.kernel_get_activity_atomic(activity_id)
        in_main = activity_id == main or activity.room_id == main
        out.append(((0 if in_main else 1, len(activity.lineage), activity_id.value), activity_id,
                    _port(dict(activity.arguments).get('port'))))
    return [(activity_id, port) for _key, activity_id, port in sorted(out, key=lambda item: item[0])]


def _port(value):
    text = str(value).strip() if value is not None else ''
    return int(text) if text.isdigit() else None
