# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обработчики лент (арх §6.1, §16; ТЗ 2.2 §2.3) — синхронные, только решение: задачу генерации ставит гейт.

Цепочка событий (навык event-handlers §7): решение → задача (кадр `task` рвёт стек) → задача пишет ответ в ленту
агента → события добавления и правки той же ленты → эти же обработчики → автор — сам агент → выход первой строкой.
Кольцо затухает на первом шаге; `emits=()` у всех подписок.

Автор — как его видит инференс: `inference.author_override` затеняет поле автора (`view.author`); сообщение агента с
пометкой `user` (замечание распознавателя) — реплика собеседника. Добавление и вставка под сообщение (ответ
распознавателя встаёт под вызовом): сообщение собеседника (не сам агент, не идущий чужой стрим) → гейт. Правка: заполнился ответ тула (`answer`,
≥ 1 чанк, автор — инструментальная активность) → сначала `finish_task`, чьё тело отработало (агент завершён —
генерации нет; отказ проверки перед запуском и ошибка тела — обычный ответ), иначе гейт;
правки сообщений самого агента и чужих стримов — мимо. Повторная генерация по правке старого ответа (сжатие) отсекается
правилом хвоста: запрос, кончающийся репликой агента, не отправляется. Рождение агента со стартовыми сообщениями
(вердикт И2) — как добавление; при `[agents].imprint_on_birth` — регулировка с действующими параметрами.

Регулировки и справки (канон v26.57) генерацию не запускают. Правка текста регулировки чужой рукой — строгий разбор по
шаблонам: совпал — значения обновляются; нет — WARNING `inference.adjust_broken`, метки сняты, сообщение — обычный
текст. Своя правка (`inference_reset`) даёт тот же текст, что в значениях, — разбор совпадает, ничего не меняется."""
from kernel.activities import FEED_EDITED, FEED_INSERTED, MessageChangePayload, added_messages, feed_changes
from kernel.entities.activity import AgentActivity, ToolActivity
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.notifications import SEVERITY_WARNING
from modules.inference import state
from modules.inference.agents import regulations
from modules.inference.build import view
from modules.inference.pipeline import gate
from modules.inference.pipeline.answer import TOKEN_RECEIVING_KEY
from modules.inference.tools import finish_task


def on_message_added(payload):
    if isinstance(payload, MessageChangePayload):
        return on_message_changed(payload)              # «заменить или добавить», ветка замены — правка (заполнение слота)
    for activity_id, message in added_messages(payload):
        if _wakes(message, activity_id):
            gate.consider(state.CTX, activity_id)
    return None


def _wakes(message, activity_id):
    """Новое сообщение будит агента — реплика собеседника (вердикт Р26): автор по затенению — не сам агент, не чужой
    недописанный стрим, не регулировка и не справка. Одно правило для добавления в конец и для вставки под сообщение
    (ответ распознавателя на вызов — заполненный отказ, вопрос — встаёт под вызовом дверью «вставить после»)."""
    if view.is_own(message, activity_id) or view.is_originals(message.meta.pairs()):
        return False                                     # автор — сам агент (с учётом затенения автора)
    found, receiving = message.meta.find_visible(TOKEN_RECEIVING_KEY)
    if found and receiving is True:
        return False
    return not _labelled(message)                        # регулировка или справка — не реплика собеседника


def _labelled(message):
    return any(message.meta.find_visible(key)[1] is True
               for key in (regulations.ADJUST_KEY, regulations.SELF_INFO_KEY))


def _edited_regulation(ctx, message):
    """Правка текста регулировки: строгий разбор по шаблонам."""
    text = ''.join(chunk.text for chunk in message.chunks_non_atomic() if hasattr(chunk, 'text'))
    old = regulations.values_of(message)
    parsed = regulations.parse(text)
    if parsed is not None:
        parsed = regulations.keep_levels(parsed, old)
    if parsed == old:
        return
    if parsed is not None:
        message.meta.set(AREA_SEMILOCAL, regulations.VALUES_KEY, parsed)
        return
    message.meta.try_delete(AREA_SEMILOCAL, regulations.ADJUST_KEY)
    message.meta.try_delete(AREA_SEMILOCAL, regulations.VALUES_KEY)
    message.meta.try_delete(AREA_GLOBAL, regulations.NO_FORWARD_KEY)
    message.meta.try_delete(AREA_GLOBAL, regulations.COMPRESS_DISABLE_KEY)
    ctx.kernel_notify_atomic(SEVERITY_WARNING, 'inference.adjust_broken',
                             f'регулировка {message.id.value} испорчена правкой: текст не совпал ни с одним шаблоном — '
                             f'метки сняты, действует регулировка выше')


def on_message_changed(payload):
    ctx = state.CTX
    for activity_id, change in feed_changes(payload):
        message = change.message
        if change.kind == FEED_INSERTED and message is not None:
            if _wakes(message, activity_id):
                gate.consider(ctx, activity_id)
            continue
        if change.kind != FEED_EDITED or message is None or view.is_own(message, activity_id):
            continue
        if message.meta.find_visible(regulations.ADJUST_KEY)[1] is True:
            _edited_regulation(ctx, message)
            continue
        found, answer = message.meta.find_visible(view.ANSWER_KEY)
        if not found or answer is not True or not message.chunk_count_non_atomic():
            continue
        author = ctx.kernel_find_activity_atomic(message.author) if message.author is not None else None
        if not isinstance(author, ToolActivity):
            continue
        if author.tool_name == finish_task.NAME and author.tool_owner == ctx.module_name:
            if finish_task.slot_finished(message):
                continue                                 # решено раньше: это правка нашей же метки
            if finish_task.body_finished(author):
                finish_task.mark_slot(message)
                finish_task.on_filled(ctx, activity_id)
                continue
        gate.consider(ctx, activity_id)
    return None


def on_agent_created(payload):
    if payload.activity_id is None or payload.restored:
        return None
    if isinstance(state.CTX.kernel_find_activity_atomic(payload.activity_id), AgentActivity):
        if state.SETTINGS.agents.imprint_on_birth:
            regulations.imprint(state.CTX, payload.activity_id)
        regulations.newborn_economy(state.CTX, payload.activity_id)
        gate.consider(state.CTX, payload.activity_id)
    return None
