# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Синхронный конвейер распознавателя (ТЗ 2.3 §2.4–§2.11) — целиком в синхронном обработчике под замком ядра.

Гейты — дешёвые первыми, выход первой строкой (§2.4); детекция в бюджете шагов (§2.5); дальше — оценка, ответ на
каждую попытку той же операцией, секреты, права, вложения, создание. Отсканированное сообщение помечается
`recognizer.scanned` всегда — распознавание одноразово (арх §4 гейт 0).

Изоляция сбоя на всё сообщение (письмо сессии модулей 10.11; решение владельца 10.11): исключение детектора или разбора
вне границы одного вызова (`respond`) — доклад ядру, отметка «отсканировано» и замечание `remark.unparsed` своему
автору: повторно сообщение не разбирается никогда (разбор — по добавлению и по перещёлкиванию флага стрима), и без
ответа под ним агент встал бы. Ошибка каскада событий не перехватывается."""
from kernel.entities.activity import RemoteRoomActivity
from kernel.entities.chunks import TextChunk
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.events.errors import EventCascadeError
from kernel.notifications import SEVERITY_INFO
from modules.recognizer import state, texts
from modules.recognizer.detector.model import Segment
from modules.recognizer.launch.common import (ANSWER_KEY, CALL_ID_KEY, DECLARATION_TYPES, FIELD_KEY, IMPORT_KEY,
                                             SCANNED_KEY, TOKEN_RECEIVING_KEY, TYPE_KEY, WHO_CAN_LAUNCH_KEY,
                                             mark_scanned, snapshot_meta)
from modules.recognizer.scoring import names



def handle(ctx, activity_id, message, *, secret_values=(), selected=()):
    """Одно сообщение ленты активности `activity_id` — от гейтов до ответов."""
    if ctx.kernel_is_snapshot_loading_atomic():
        return
    if isinstance(ctx.kernel_find_activity_atomic(activity_id), RemoteRoomActivity):
        return                                           # зеркало удалённой комнаты: вызов исполнил её распознаватель
    meta = message.meta
    if meta.find_visible("recognizer.path_pending")[1]:
        return
    if meta.find_visible(SCANNED_KEY)[0]:
        return
    if meta.find_visible(IMPORT_KEY)[0] or meta.find_visible(ANSWER_KEY)[0]:
        return
    if meta.find_visible(TYPE_KEY)[1] in DECLARATION_TYPES:
        return                                           # право или проза роли — документ, не вызов
    if meta.find_visible(TOKEN_RECEIVING_KEY)[1] is True:
        return                                           # недописанный ответ: разбор — по перещёлкиванию флага
    found = segments(message)
    if not found:
        _mark_scanned(message)
        return
    if oversized(found):
        _mark_scanned(message)
        ctx.kernel_notify_atomic(SEVERITY_INFO, 'recognizer.oversized_message',
                                 f'сообщение {message.id.value} больше предела сканирования — не сканировалось')
        return
    try:
        _respond(ctx, activity_id, message, found, secret_values, selected)
    except EventCascadeError:
        raise
    except Exception as error:                           # граница изоляции — одно сообщение (решение владельца 10.11)
        from modules.recognizer.launch.respond import ERROR_KIND
        ctx.kernel_report_error_atomic(error, ERROR_KIND, where=f'распознаватель, разбор сообщения {message.id.value}; '
                                                                f'активность {activity_id.value}')
        _mark_scanned(message)
        if _own(ctx, activity_id, message):
            from modules.recognizer.remarks import notes
            notes.put(ctx, activity_id, texts.text('remark.unparsed'))


def _respond(ctx, activity_id, message, found, secret_values, selected):
    report = state.DETECTOR.detect(found, lambda name: known(ctx, name))
    if not report.calls and not report.attempts:
        _mark_scanned(message)
        return
    if not _own(ctx, activity_id, message):
        _mark_scanned(message)                           # чужой автор — не наш собеседник: без замечаний
        return
    from modules.recognizer.launch import respond
    respond.respond(ctx, activity_id, message, report, secret_values=secret_values, selected=selected)


def _own(ctx, activity_id, message):
    """Автор — наш собеседник: сама активность или её доп-автор."""
    return message.author == activity_id or _extra_author(ctx, activity_id, message.author)


def known(ctx, name):
    """Есть ли такой тул (имя или алиас; после безопасной нормализации) → каноническое имя или `None`."""
    if not isinstance(name, str) or not name:
        return None
    aliases = state.SETTINGS.detector.allow_aliases
    for candidate in (name, names.normalize(name)):
        if candidate:
            found = ctx.kernel_find_tool_atomic(candidate, aliases)
            if found is not None:
                return found[0].name
    return None


def oversized(found):
    """Текст сообщения больше предела сканирования (`[detector].max_message_size`)."""
    return sum(len(segment.text.encode('utf-8')) for segment in found) > state.SETTINGS.detector.max_message_size


def segments(message):
    """Текстовые чанки сообщения — сегменты детектора (поле инференса и id вызова — из меты чанка)."""
    out = []
    for index, chunk in enumerate(message.chunks_non_atomic()):
        if not isinstance(chunk, TextChunk):
            continue
        found, field = chunk.meta.find_visible(FIELD_KEY)
        _, call_id = chunk.meta.find_visible(CALL_ID_KEY)
        out.append(Segment(index, chunk.text, field if found else None, call_id))
    return tuple(out)


def _extra_author(ctx, activity_id, author):
    """Доп-автор (концепт «Дополнительные авторы», вердикт Р12): ключ меты со списком авторов (id через `;` или
    списком), ближайшее такое сообщение восходящим поиском."""
    if author is None or not hasattr(author, 'value'):
        return False
    from kernel.entities.predicates import MessagePredicate, SearchOptions
    found = ctx.kernel_find_message_ascending_atomic(activity_id, MessagePredicate(meta_key=WHO_CAN_LAUNCH_KEY),
                                                     SearchOptions(backwards=True, snapshot=True))
    if found is None:
        return False
    listed = snapshot_meta(found[1]).get(WHO_CAN_LAUNCH_KEY)
    if isinstance(listed, str):
        listed = listed.split(';')
    return isinstance(listed, (list, tuple)) and author.value in [str(item).strip() for item in listed]


def _mark_scanned(message):
    mark_scanned(message)
