# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Замечания и вопросы в ленте (ТЗ 2.3 §2.14; концепт «Замечания и вопросы»; арх модуля §8).

Это обычные сообщения в конец ленты, а не ответы на вызов: автор — вызвавшая активность, мета
`inference.author_override='user'` (модель видит реплику собеседника, а не свою), без `type` (не уезжают в голову
запроса). Помечены `recognizer.scanned`: образец вызова в замечании — не вызов. Подача — внешний факт («в вызове
сломано X»), не «перепроверь себя».

Частота замечаний — накопитель `recognizer.remark_debt` в мете активности (вердикт Р22): исполненный вызов прибавляет
`1 − похожесть`, долг дошёл до порога `[remarks].debt_threshold` — замечание и минус порог. При пороге 1 пять
вызовов с похожестью 0.8 — ровно одно замечание. Сила
замечания — по `1 − похожесть` (вердикт Р21): уровень 0 — мелочь, 9 — жёстко."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from modules.recognizer import state, texts
from modules.recognizer.launch.common import (AUTHOR_OVERRIDE_KEY, AUTHOR_OVERRIDE_USER, REMARK_DEBT_KEY,
                                             SCANNED_KEY)
from modules.recognizer.remarks import samples

LEVELS = 10
HARDEST = LEVELS - 1


def put(ctx, activity_id, text):
    """Замечание или вопрос — в конец ленты вызвавшей активности."""
    message = Message((TextChunk(text),), author=activity_id)
    message.meta.set(AREA_GLOBAL, AUTHOR_OVERRIDE_KEY, AUTHOR_OVERRIDE_USER)
    message.meta.set(AREA_SEMILOCAL, SCANNED_KEY, True)
    ctx.kernel_add_message_atomic(activity_id, message)


def level(similarity):
    return min(HARDEST, max(0, int((1.0 - similarity) * LEVELS)))


def remark(ctx, call, tool, arguments, similarity, defects, secrets=frozenset(), head=None):
    """Текст замечания: тон по похожести, конкретика по дефектам, образец правильного вызова в колее модели."""
    parts = [head if head is not None else texts.text(f'remark.level.{level(similarity)}', tool=call.name)]
    kinds = []
    for defect in defects:
        kind = getattr(defect, 'kind', defect)
        if kind not in kinds and texts.has(f'defect.{kind}'):
            kinds.append(kind)
    if kinds:
        parts.append(texts.text('remark.defects', list='; '.join(texts.text(f'defect.{kind}') for kind in kinds)))
    parts.append(texts.text('remark.sample'))
    parts.append(samples.sample(ctx, call, tool, arguments, secrets))
    return '\n'.join(parts)


def owe(ctx, activity_id, similarity):
    """Прибавить долг вызова; вернуть, пора ли замечание (тогда долг уже уменьшен на порог `[remarks].debt_threshold`)."""
    meta = ctx.kernel_find_activity_atomic(activity_id).meta
    found, debt = meta.find_visible(REMARK_DEBT_KEY)
    threshold = state.SETTINGS.remarks.debt_threshold
    debt = (debt if found and isinstance(debt, (int, float)) else 0.0) + max(0.0, 1.0 - similarity)
    due = debt >= threshold
    if due:
        debt -= threshold
    if found or debt > 0:
        meta.set(AREA_SEMILOCAL, REMARK_DEBT_KEY, round(debt, 6))
    return due


def secrets_of(tool_info):
    return frozenset(argument.name for argument in tool_info.arguments if argument.secret) if tool_info else frozenset()
