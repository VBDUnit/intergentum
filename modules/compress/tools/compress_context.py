# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тул `compress_context` — сжать ленту активности сейчас (арх §7, §7а; решение архитектора 27.10: регистрирует модуль
сжатия). Его зовёт пункт меню GUI «Сжать контекст» (лентой GUI-активности, с её правами) и агент по праву. Цель —
`target_activity_id`, по умолчанию — вызвавшая активность (своя лента); политика — по имени, по умолчанию — политика
модуля по умолчанию. Тело — `compress_feed` над всей лентой; ответ — короткий итог словами.

Снимок посреди работы: сжатие не влито (транзакция) — после загрузки тело стартует заново с теми же аргументами
(рестарт безопасен: лента не тронута)."""
from kernel.activities import ActivityNotFoundError, FeedRangeError
from kernel.entities.identifiers import AgentActivityId, Identifier, IdentifierError, RoomId, ToolActivityId
from kernel.tools import ToolArgument
from modules.compress import catalog, feed, state, texts
from modules.compress import policy as model

NAME = 'compress_context'
ACTIVITY_KINDS = (AgentActivityId, ToolActivityId, RoomId)


def _target(value):
    """`(id цели, None)` либо `(None, текст отказа)`; пусто — вызвавшая активность."""
    if value:
        try:
            return Identifier.parse(str(value).strip(), expected=ACTIVITY_KINDS), None
        except IdentifierError as error:
            return None, texts.refusal('bad_id', text=value, error=error)
    emitter = state.CTX.kernel_get_current_activity_atomic().emitter_id
    return (emitter, None) if emitter is not None else (None, texts.refusal('no_target'))


def _summary(report):
    if report['success'] and not report['phases']:
        return texts.text('nothing')
    if not report['success']:
        return texts.text('failed', reason=report['reason'] or report['outcome'])
    metrics = '; '.join(texts.text('metric', name=name, before=before, after=after, target=target)
                        for (name, before, target), (_, after, _) in zip(report['metrics_before'],
                                                                           report['metrics_after']))
    return texts.text('done', policy=report['policy'], metrics=metrics)


async def body(target_activity_id='', policy=''):
    target, refusal = _target(target_activity_id)
    if refusal is not None:
        return refusal
    try:
        report = await feed.compress_feed(target, policy=(policy or '').strip() or None, exclusive=True)
    except feed.CompressionRunningError:
        return texts.refusal('running', target=target.value)
    except ActivityNotFoundError:
        return texts.refusal('gone', target=target.value)
    except (catalog.PolicyNotFoundError, model.PolicyError, FeedRangeError) as error:
        return texts.refusal('policy', error=error)
    return _summary(report)


DESCRIPTOR = dict(
    name=NAME,
    description={
        'ru': 'Сжать контекст — ленту сообщений агента — сейчас: старое пересказывается и ужимается, пока лента не '
              'станет короче целей политики сжатия. Права, роль и незавершённые вызовы тулов не трогаются. Ответ — '
              'что было и что стало.',
        'en': 'Compress the context — an agent\'s message feed — now: older content is summarised and shrunk until '
              'the feed fits the compression policy targets. Rights, the role and unfinished tool calls are left '
              'untouched. The answer says what it was and what it became.'},
    arguments=(
        ToolArgument('target_activity_id', 'text', {
            'ru': 'чью ленту сжать (id активности); пусто — свою', 'en': 'whose feed to compress (activity id); empty — '
                                                                        'your own'}, optional=True),
        ToolArgument('policy', 'text', {
            'ru': 'имя политики сжатия; пусто — по умолчанию', 'en': 'compression policy name; empty — the default'},
            optional=True),
    ),
    # Политики и дополнения читаются с диска актами `fs.*` — тулу нужен флаг внешнего взаимодействия.
    external=True,
    default_timeout=900,
)
