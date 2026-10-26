# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Прогресс вызова (концепт «Обратная связь»: уведомление ложится в ленту инструментальной активности вызова; вход
тула — первое сообщение, выход — последнее, середина на них не влияет).

Токен прогресса — идентификатор инструментальной активности вызова; соединение помнит токены своих идущих вызовов
(`connection.progress`), и уведомление с чужим или устаревшим токеном отбрасывается: сервер не может писать в ленты,
которые ему не принадлежат. Лимиты — вид `notification` (`feedback.limits`).
"""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_SEMILOCAL
from modules.mcp_tools import texts
from modules.mcp_tools.feedback import limits
from modules.mcp_tools.lib import mcpwire
from modules.mcp_tools.lib.mcpwire import tools as wire_tools


#: Мета сообщения прогресса в ленте вызова: середина, не выход — по ней каскад восстановления отличает прогресс от
#: готового ответа (арх §7, ступень 0).
PROGRESS_META = 'mcp_tools.progress'


def on_progress(connection, notification):
    """Обработчик `notifications/progress` (синхронный, в цикле событий): сообщение в ленту вызова."""
    try:
        progress = wire_tools.Progress.from_params(notification.params)
    except mcpwire.McpWireError:
        return None                                 # битое уведомление: ответа на уведомления не бывает
    found, activity_id = connection.progress.try_get(str(progress.token))
    if not found:
        return None
    text = texts.text('progress', progress=_number(progress.progress),
                      total=f' / {_number(progress.total)}' if progress.total is not None else '',
                      message=f': {progress.message}' if progress.message else '')
    settings = connection.settings.limits
    try:
        connection.limiter.check(limits.NOTIFICATION, len(text), settings.max_notification_len)
    except limits.Refused:
        return None
    ctx = connection.ctx
    if ctx.kernel_find_activity_atomic(activity_id) is None:
        return None
    message = Message((TextChunk(text),), author=activity_id)
    message.meta.set(AREA_SEMILOCAL, PROGRESS_META, True)
    ctx.kernel_add_message_atomic(activity_id, message)
    return None


def _number(value):
    return int(value) if isinstance(value, float) and value.is_integer() else value


def on_log(connection, notification):
    """Обработчик `notifications/message` (журнал сервера): к вызову не привязан, содержимое оператору нельзя
    (Redaction §14а) — только учёт в лимитах уведомлений (вопрос В4 ночного файла)."""
    try:
        connection.limiter.check(limits.NOTIFICATION)
    except limits.Refused:
        pass                                        # превышение уже доложено лимитами; журнал и так не хранится
    return None
