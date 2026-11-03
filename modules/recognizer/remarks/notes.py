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
замечания — по `1 − похожесть` (вердикт Р21): уровень 0 — мелочь, 9 — жёстко.

Решения владельца 03.11 (ТЗ контракта вызова §2.2, §2.5; заменяют решение 02.11 «без образца и перечня поломок»):
замечание о неисполненном вызове называет факт — незнакомые аргументы с перечнем тех, что у тула есть, недостающие
обязательные; это факт, не инструкция «перепиши так». Образец печати ядра — только когда ошибок записи подряд не
меньше `[remarks].sample_after` (`recognizer.error_streak` активности). Реплика — без автора (не слова самого агента),
подпись для инференса — `inference.from`."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from modules.recognizer import state, texts
from modules.recognizer.detector.model import ARG_MISSING, ARG_UNKNOWN, NAME_FAR, NAME_TOKENS, NAME_TYPO

#: Имя написано так, что это другой тул (не регистр и не префикс): факт — «такого нет, ближайший — …».
NAME_FACTS = frozenset((NAME_TYPO, NAME_TOKENS, NAME_FAR))
from modules.recognizer.launch.common import (AUTHOR_OVERRIDE_KEY, AUTHOR_OVERRIDE_USER, ERROR_STREAK_KEY, FROM_KEY,
                                             REMARK_DEBT_KEY, SCANNED_KEY)

#: Заглушка значения в образце (печать ядра): образец показывает форму, не подсказывает значение.
SAMPLE_VALUE = '<value>'

LEVELS = 10
HARDEST = LEVELS - 1


def put(ctx, activity_id, text):
    """Замечание или вопрос — в конец ленты вызвавшей активности: без автора, подпись парсера для инференса."""
    message = Message((TextChunk(text),))
    message.meta.set(AREA_GLOBAL, AUTHOR_OVERRIDE_KEY, AUTHOR_OVERRIDE_USER)
    message.meta.set(AREA_GLOBAL, FROM_KEY, texts.text('from.parser'))
    message.meta.set(AREA_SEMILOCAL, SCANNED_KEY, True)
    ctx.kernel_add_message_atomic(activity_id, message)


def level(similarity):
    return min(HARDEST, max(0, int((1.0 - similarity) * LEVELS)))


def remark(ctx, call, similarity, head=None):
    """Замечание об исполненном вызове (долг, размышление, секрет): фраза с именем тула, тон по похожести."""
    return head if head is not None else texts.text(f'remark.level.{level(similarity)}', tool=call.name)


def not_run(ctx, call, similarity, tool, defects):
    """Замечание о неисполненном вызове: факты — имя (такого тула нет, ближайший — …), аргументы (незнакомые — с
    перечнем тех, что есть; недостающие обязательные); фактов нет — фраза по похожести."""
    facts = arguments_facts(tool, defects)
    if tool is not None and any(defect.kind in NAME_FACTS for defect in defects):
        facts.insert(0, texts.text('fact.name', written=call.name, tool=tool.name))
    if not facts:
        return texts.text(f'remark.level.{level(similarity)}', tool=call.name)
    return ' '.join([texts.text('remark.not_run', tool=call.name)] + facts)


def arguments_facts(tool, defects):
    """Факты об аргументах по дефектам сопоставления: `[]` — нет ни незнакомых, ни недостающих."""
    if tool is None:
        return []
    unknown = [defect.detail for defect in defects if defect.kind == ARG_UNKNOWN]
    missing = [defect.detail for defect in defects if defect.kind == ARG_MISSING]
    out = []
    if unknown:
        out.append(texts.text('fact.unknown', tool=tool.name, names=_quoted(unknown),
                              allowed=', '.join(argument.name for argument in tool.arguments) or '—'))
    if missing:
        out.append(texts.text('fact.missing', names=_quoted(missing)))
    return out


def _quoted(names):
    return ', '.join(f'«{name}»' for name in names)


def streak(ctx, activity_id, failed):
    """Ошибки записи подряд: `failed` — прибавить одну и вернуть, пора ли образец; иначе — обнулить, `False`."""
    meta = ctx.kernel_find_activity_atomic(activity_id).meta
    found, value = meta.find_visible(ERROR_STREAK_KEY)
    count = value if found and isinstance(value, int) and not isinstance(value, bool) else 0
    if not failed:
        if count:
            meta.set(AREA_SEMILOCAL, ERROR_STREAK_KEY, 0)
        return False
    count += 1
    meta.set(AREA_SEMILOCAL, ERROR_STREAK_KEY, count)
    return count >= state.SETTINGS.remarks.sample_after


def sample(ctx, tool, arguments):
    """Образец вызова печатью ядра: обязательные аргументы тула и те из написанных, что у тула есть, — заглушками."""
    written = {name for name, _value in arguments}
    names = [argument.name for argument in tool.arguments if not argument.optional or argument.name in written]
    printed = ctx.kernel_generate_tool_call_text_atomic(tool.name, tuple((name, SAMPLE_VALUE) for name in names))
    return texts.text('remark.sample', tool=tool.name, sample=printed)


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
