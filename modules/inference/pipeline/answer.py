# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Запись ответа в ленту — единый внутренний вид (концепт инференса «Единый внутренний вид ответа»; арх §6.2 шаги 4–6,
канон v26.55): одно сообщение от агента; каждое поле ответа — свой чанк с `inference.field`; порции поля склеиваются
в хвостовой чанк поля (`kernel_append_chunk_atomic(concatenate=True)`: чанк без меты продолжает ряд и отдаёт мету
первого); нативный вызов — отдельным чанком эталонного синтаксиса ядра с `inference.call_id` и штампом; вызов с
неразбираемыми аргументами — текстом в поле `content` и WARNING; рассуждения — с подписью и штампом.

М-5: сообщение рождается с `inference.token_receiving = true`; перещёлкивание в `false` — вместе с паспортом
`inference.usage` одной операцией меты, последним изменением. Ключи — полулокальные инференса (вердикт И5)."""
from kernel.activities import MessageNotFoundError
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.notifications import SEVERITY_WARNING
from modules.inference.build import view
from modules.inference.providers.families.base import call_arguments

TOKEN_RECEIVING_KEY = 'inference.token_receiving'
INTERRUPTED_KEY = 'inference.interrupted'
# CANON-QUESTION: реестр 120 и арх §15 держат `inference.usage` локальным, вердикт И5 (ТЗ 2.2) — полулокальным; М-5
# требует паспорт и перещёлкивание ОДНОЙ операцией меты, а одна операция пишет одну область — ключ здесь полулокальный.
USAGE_KEY = 'inference.usage'


class AnswerWriter:
    def __init__(self, ctx, agent_id, stamp, anchor=None, *, alive=None):
        self._alive = alive or (lambda: True)          # жизнь мира, в которой начат ответ: сменилась — не пишем
        self._ctx = ctx
        self._agent = agent_id
        self._stamp = stamp
        self._anchor = anchor
        self.message_id = None
        self._field = None                      # поле хвостового чанка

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

    def finish(self, usage, *, interrupted=False):
        """М-5: паспорт и перещёлкивание одной операцией меты — последнее изменение сообщения."""
        if self.message_id is None or not self._alive():
            return
        message = self._ctx.kernel_get_message_atomic(self._agent, self.message_id)
        pairs = [(TOKEN_RECEIVING_KEY, False), (USAGE_KEY, usage or {})]
        if interrupted:
            pairs.append((INTERRUPTED_KEY, True))
        message.meta.set_many(AREA_SEMILOCAL, pairs)

    def _chunk(self, field, text, extra=()):
        chunk = TextChunk(text)
        chunk.meta.set(AREA_SEMILOCAL, view.FIELD_KEY, field)
        for key, value in extra:
            chunk.meta.set(AREA_SEMILOCAL, key, value)
        return chunk

    def _put(self, chunk, *, concatenate=False):
        if self.message_id is None:
            message = Message((chunk,), author=self._agent)
            message.meta.set(AREA_SEMILOCAL, TOKEN_RECEIVING_KEY, True)
            self.message_id = self._born(message)
        else:
            self._ctx.kernel_append_chunk_atomic(self._agent, self.message_id, chunk, concatenate=concatenate)

    def _born(self, message):
        """Ответ ложится сразу за последним сообщением, которое видела генерация, — не в конец ленты: реплики, пришедшие
        во время потока, остаются ниже ответа, и догоняющая генерация их видит (иначе правило хвоста-ассистента
        оставило бы их без ответа навсегда). Якорь исчез — в конец."""
        # CANON-QUESTION: арх §6.2 шаг 4 — «kernel_add_message_atomic» (в конец); с правилом хвоста v26.55 это теряет
        # реплики, пришедшие между запросом и первой порцией. Здесь — вставка после якоря; вопрос — в отчёте захода 2.2.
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
        text = self._ctx.kernel_format_tool_call_non_atomic(event['name'], arguments)
        self._put(self._chunk(view.FIELD_TOOL_CALLS, text,
                              ((view.CALL_ID_KEY, str(event.get('id', ''))), (view.STAMP_KEY, self._stamp))))
        self._field = view.FIELD_TOOL_CALLS

    def _raw_call(self, name, arguments_text):
        self._ctx.kernel_notify_atomic(SEVERITY_WARNING, 'inference.native_call_unparsed',
                                       f'нативный вызов «{name}» с неразбираемыми аргументами — текстом в content '
                                       f'(провайдер {self._stamp})')
        self._put(self._chunk(view.FIELD_CONTENT, f'{name}\n{arguments_text}'))
        self._field = view.FIELD_CONTENT
