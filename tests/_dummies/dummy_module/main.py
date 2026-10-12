# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дамми-модуль: образец раскладки и протокола модуля (навык `modules` §3–§4). Ничего не делает.

Здесь ровно восемь функций протокола и ничего больше: тел тулов, актов и обработчиков у дамми нет,
подпапки `tools/`, `acts/`, `handlers/` пустые — они показывают формат, а не работу. Состояния у
модуля нет, поэтому обе `get_*_state` честно возвращают `None` («кухни нет» — законная строка).

Назначение: первый испытуемый менеджера модулей (заход 1.13) и образец формата для авторов модулей.
Полезной логики здесь не появляется никогда — для неё есть настоящие модули.
"""


def init(ctx) -> None:
    """Загрузка: состояние, регистрации, подписки. У дамми — ничего."""
    return None


def unload(ctx) -> None:
    """Выгрузка: снятие в обратном порядке, ресурсы. У дамми — ничего."""
    return None


def get_i_state(ctx, capture, tool_activities):
    """Полное состояние модуля для I-кадра снимка. Состояния нет — `None`."""
    return None


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    """Изменения для P-кадра (чистая функция). Состояния нет — `None`."""
    return None


def restore_state(ctx, i_state, p_state_list, load_params) -> None:
    """Восстановление состояния модуля из снимка. Восстанавливать нечего."""
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    """Состояние ОДНОГО исполнения тула для I-кадра. Тулов нет — `None`."""
    return None


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    """Изменения состояния исполнения тула для P-кадра (чистая функция). Тулов нет — `None`."""
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    """Тело для восстановленной инструментальной активности. Тулов нет — восстанавливать нечего."""
    return None
