# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ожидания утверждения `user_confirmed` после вливания снимка (`assertions/user_confirmed.py`): мир сменился —
ожидания прежнего мира (исходы, id вопросов) больше не про него. Проверяемые тулы перепроверят права и найдут своих
воскрешённых `ask_user`; ответ, данный до перемотки в прежнем мире, в новый не переносится. Только запись в словарь
модуля под замком, ни одного акта."""
from modules.gui import state


def on_snapshot_loaded(payload):
    state.CONFIRMS.clear()
    return None
