# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Запись ответа в ленту — единый внутренний вид (концепт инференса «Единый внутренний вид ответа»; арх §6.2 шаги 4–6,
канон v26.55): одно сообщение от агента; каждое поле ответа — свой чанк с `inference.field`; порции поля склеиваются
в хвостовой чанк поля (`kernel_append_chunk_atomic(concatenate=True)`: чанк без меты продолжает ряд и отдаёт мету
первого); нативный вызов — отдельным чанком эталонного синтаксиса ядра с `inference.call_id` и штампом; вызов с
неразбираемыми аргументами — текстом в поле `content` и WARNING; рассуждения — с подписью и штампом.

Сообщение ответа рождается пустым в момент отправки (`open` сразу после успешного `begin`; вердикт 1 к отчёту 2.2):
место ответа занято, всё, что придёт в ленту во время потока, ляжет ниже. На паузе мира лента не меняется — рождение
откладывается до первой вставки после снятия. Ответ без единой порции (сбой до первой порции, пустой ответ, обрыв,
выгрузка) следов не оставляет: пустое сообщение удаляется.

М-5: сообщение рождается с `inference.token_receiving = true`; перещёлкивание в `false` — вместе с паспортом
`inference.usage` одной операцией меты, последним изменением. Ключи — полулокальные инференса (вердикт И5)."""
from kernel.activities import KEEP_META, ActivityNotFoundError, MessageNotFoundError
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.notifications import SEVERITY_WARNING
from modules.inference.build import view
from modules.inference.providers.families.base import call_arguments

TOKEN_RECEIVING_KEY = 'inference.token_receiving'
COMPRESS_DISABLE_KEY = 'compress.disable'
INTERRUPTED_KEY = view.INTERRUPTED_KEY
# Полулокальный (вердикт 2 к отчёту 2.2): М-5 требует паспорт и перещёлкивание ОДНОЙ операцией меты, а одна операция
# пишет одну область.
USAGE_KEY = view.USAGE_KEY


class AnswerWriter:
    def __init__(self, ctx, agent_id, stamp, anchor=None, *, alive=None):
        self._alive = alive or (lambda: True)          # жизнь мира, в которой начат ответ: сменилась — не пишем
        self._ctx = ctx
        self._agent = agent_id
        self._stamp = stamp
        self._anchor = anchor
        self.message_id = None
        self.received = False                   # пришла ли хоть одна порция в сообщение
        self.writes = 0                         # сколько порций записал этот писатель (продолжение — с нуля)
        self._protection = None
        self._field = None                      # поле хвостового чанка

    def open(self):
        """Рождение пустого ответа при отправке; на паузе мира — позже, первой вставкой."""
        if self.message_id is not None or not self._alive() or self._ctx.kernel_is_world_paused_atomic() \
                or not self._ctx.kernel_activity_exists_atomic(self._agent):
            return
        self.message_id = self._born(self._message(()))

    def resume(self, message_id):
        """`continuation` (арх §17а): ответ уже есть — полуответ; порции дописываются в него. Он снова «принимает»
        и больше не оборван (М-5 перещёлкнет `finish`, новый обрыв пометит снова)."""
        message = self._ctx.kernel_get_message_atomic(self._agent, message_id)
        self._protect(message)
        message.meta.set(AREA_SEMILOCAL, TOKEN_RECEIVING_KEY, True)
        message.meta.try_delete(AREA_SEMILOCAL, INTERRUPTED_KEY)
        chunks = message.chunks_non_atomic()
        self._field = view.chunk_value(chunks[-1], view.FIELD_KEY) if chunks else None
        self.message_id = message_id
        self.received = True

    def apply(self, events):
        if not self._alive():
            return
        for event in events:
            kind = event.get('kind')
            if kind == 'text' and event.get('text'):
                self._text(event['field'], event['text'])
            elif kind == 'signature':
                self._signature(event['value'])
            elif kind == 'tool_call':
                self._tool_call(event)
            elif kind == 'tool_call_raw':
                self._raw_call(event['name'], event['arguments_text'])
            elif kind == 'retag':
                self._retag(event['field'])

    def finish(self, usage, *, interrupted=False):
        """М-5: паспорт и перещёлкивание одной операцией меты — последнее изменение сообщения."""
        if self.message_id is None or not self._alive():
            return
        if not self.received:
            self.discard()
            return
        message = self._ctx.kernel_get_message_atomic(self._agent, self.message_id)
        pairs = [(TOKEN_RECEIVING_KEY, False), (USAGE_KEY, usage or {})]
        if interrupted:
            pairs.append((INTERRUPTED_KEY, True))
        # Обе операции идут в одном шаге задачи: сжатие не замораживает ленту между ними.
        self.release()
        message.meta.set_many(AREA_SEMILOCAL, pairs)

    def discard(self):
        """Пустой ответ — следов в ленте нет (порций не было: удалять нечего, кроме места)."""
        message_id, self.message_id = self.message_id, None
        if message_id is None or self.received or not self._alive() \
                or not self._ctx.kernel_activity_exists_atomic(self._agent):
            return
        self.release()
        try:
            self._ctx.kernel_remove_message_atomic(self._agent, message_id)
        except MessageNotFoundError:
            pass                                    # сообщение уже убрали — удалять нечего

    def _protect(self, message):
        scope = message.meta.scope(AREA_GLOBAL, COMPRESS_DISABLE_KEY)
        scope.__enter__()
        self._protection = scope

    def release(self):
        """Снять собственный скоуп, в том числе при отмене или смене мира."""
        scope, self._protection = self._protection, None
        if scope is not None:
            try:
                scope.__exit__(None, None, None)
            except (ActivityNotFoundError, MessageNotFoundError):
                pass  # носитель защиты удалён вместе со своей метой

    def _chunk(self, field, text, extra=()):
        chunk = TextChunk(text)
        chunk.meta.set(AREA_SEMILOCAL, view.FIELD_KEY, field)
        for key, value in extra:
            chunk.meta.set(AREA_SEMILOCAL, key, value)
        return chunk

    def _message(self, chunks):
        message = Message(chunks, author=self._agent)
        message.meta.set(AREA_SEMILOCAL, TOKEN_RECEIVING_KEY, True)
        self._protect(message)
        return message

    def _put(self, chunk, *, concatenate=False):
        if self.message_id is None:
            self.message_id = self._born(self._message((chunk,)))
        else:
            self._ctx.kernel_append_chunk_atomic(self._agent, self.message_id, chunk, concatenate=concatenate)
        self.received = True
        self.writes += 1

    def _born(self, message):
        """Ответ ложится сразу за последним сообщением, которое видел запрос: в обычном случае это конец ленты; реплика,
        проскочившая между снимком ленты и рождением ответа, остаётся ниже ответа — её увидит догоняющая генерация
        (триггер «после конца потока ниже ответа — чужое»). Якорь исчез — в конец."""
        if self._anchor is not None:
            try:
                return self._ctx.kernel_insert_message_after_atomic(self._agent, self._anchor, message)
            except MessageNotFoundError:
                pass
        return self._ctx.kernel_add_message_atomic(self._agent, message)

    def _text(self, field, text):
        if field == self._field:
            self._put(TextChunk(text), concatenate=True)
            return
        extra = ((view.STAMP_KEY, self._stamp),) if field == view.FIELD_THINKING else ()
        self._put(self._chunk(field, text, extra))
        self._field = field

    def _retag(self, field):
        """Уже записанный текст `content` этого ответа — на самом деле размышление (одинокий закрывающий тег,
        `pipeline/reasoning_tags.py`): одной заменой содержимого чанки поля `content` становятся одним чанком `field`
        на месте первого из них; прочие чанки и мета сообщения — как были."""
        if self.message_id is None:
            return
        chunks = self._ctx.kernel_get_message_atomic(self._agent, self.message_id).chunks_non_atomic()
        texts = [chunk.text for chunk in chunks if view.chunk_value(chunk, view.FIELD_KEY) == view.FIELD_CONTENT]
        if not texts:
            return
        extra = ((view.STAMP_KEY, self._stamp),) if field == view.FIELD_THINKING else ()
        merged = self._chunk(field, ''.join(texts), extra)
        out = []
        for chunk in chunks:
            if view.chunk_value(chunk, view.FIELD_KEY) != view.FIELD_CONTENT:
                out.append(chunk)
            elif merged is not None:
                out.append(merged)
                merged = None
        self._ctx.kernel_replace_message_content_atomic(self._agent, self.message_id, Message(out, author=self._agent),
                                                       KEEP_META)
        self._field = field

    def _signature(self, value):
        """Подпись приходит к уже записанному блоку рассуждений: мета его чанка (чанк неизменяем, мета — нет)."""
        if self.message_id is None:
            return
        message = self._ctx.kernel_get_message_atomic(self._agent, self.message_id)
        for chunk in reversed(message.chunks_non_atomic()):
            if view.chunk_value(chunk, view.FIELD_KEY) == view.FIELD_THINKING:
                chunk.meta.set(AREA_SEMILOCAL, view.SIGNATURE_KEY, value)
                return

    def _tool_call(self, event):
        arguments = call_arguments(event.get('arguments'))
        if arguments is None:
            self._raw_call(event.get('name', '?'), str(event.get('arguments')))
            return
        text = self._ctx.kernel_generate_tool_call_text_atomic(event['name'], arguments)
        self._put(self._chunk(view.FIELD_TOOL_CALLS, text,
                              ((view.CALL_ID_KEY, str(event.get('id', ''))), (view.STAMP_KEY, self._stamp))))
        self._field = view.FIELD_TOOL_CALLS

    def _raw_call(self, name, arguments_text):
        self._ctx.kernel_notify_atomic(SEVERITY_WARNING, 'inference.native_call_unparsed',
                                       f'нативный вызов «{name}» с неразбираемыми аргументами — текстом в content '
                                       f'(провайдер {self._stamp})')
        self._put(self._chunk(view.FIELD_CONTENT, f'{name}\n{arguments_text}'))
        self._field = view.FIELD_CONTENT
