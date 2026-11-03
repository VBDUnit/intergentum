# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Разовые записки агентам о новой и снятой связи (решение владельца 03.11; прежде их писал gui).

Записка — обычное сообщение в ленту агента, один раз, в момент, когда право писать появилось или пропало; строка
проекции «Каналы связи» — отдельно (`channels.py`), описание связи в записке не повторяется. Что писать, решает итог:
до и после вызова — может ли X писать Y и Y писать X (распознаватель по правам). Ничего не изменилось — записок нет
(повтор вызова, рестарт после снимка).

- Новая односторонняя «X пишет Y»: X — «теперь можешь писать Y» (будит), Y — «X может тебе писать» (не будит).
- После вызова оба пишут друг другу — разговор, инициатор один: тот, кто в `from_activity_id`. Ему — «начни ты»
  (будит), второму — «начнёт он, ты отвечаешь» (не будит).
- Снятие — записки обоим, никого не будят.

«Не будить» — скоуп `inference.disable` у меты агента на время вставки (замок модулей, реестр 120): гейт инференса
генерацию не ставит. На каждой записке — `no_forward`: пересылка не возьмёт её «результатом» агента. Тулы-концы
записок не получают — у них нет LLM."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from modules.graphs import channels, common, state, texts

INFERENCE_DISABLE_KEY = 'inference.disable'
NO_FORWARD_KEY = 'no_forward'


def can_write(sender, target, tool):
    """Пропустил бы распознаватель «sender пишет target» сейчас (неизвестно — нет)."""
    return common.recognizer_allows(sender.id, tool, {common.TARGET_ARGUMENT: target.id.value}) is True


def ways(first, second, tool):
    """`(first пишет second, second пишет first)` сейчас."""
    return can_write(first, second, tool), can_write(second, first, tool)


def _put(activity, line, wake):
    if not channels.is_agent(activity):
        return
    message = Message((TextChunk(line),))
    message.meta.set(AREA_GLOBAL, NO_FORWARD_KEY, True)
    if wake:
        state.CTX.kernel_add_message_atomic(activity.id, message)
        return
    with activity.meta.scope(AREA_GLOBAL, INFERENCE_DISABLE_KEY):
        state.CTX.kernel_add_message_atomic(activity.id, message)


def linked(first, second, tool, before, after):
    """Записки после `graph_add_edge*`: `first` — `from_activity_id` (инициатор разговора)."""
    new = (after[0] and not before[0], after[1] and not before[1])
    if not any(new):
        return
    if all(after):
        _put(first, texts.text('note_dialog_start', other=second.id.value, tool=tool), True)
        _put(second, texts.text('note_dialog_wait', other=first.id.value, tool=tool), False)
        return
    sender, target = (first, second) if new[0] else (second, first)
    _put(sender, texts.text('note_can_write', target=target.id.value, tool=tool), True)
    _put(target, texts.text('note_can_be_written', source=sender.id.value), False)


def unlinked(first, second, before, after):
    """Записки после `graph_remove_edge*`: пропавшие направления; никого не будят."""
    lost = (before[0] and not after[0], before[1] and not after[1])
    if not any(lost):
        return
    if all(lost):
        _put(first, texts.text('note_no_more_dialog', other=second.id.value), False)
        _put(second, texts.text('note_no_more_dialog', other=first.id.value), False)
        return
    sender, target = (first, second) if lost[0] else (second, first)
    _put(sender, texts.text('note_no_more_write', target=target.id.value), False)
    _put(target, texts.text('note_no_more_written', source=sender.id.value), False)
