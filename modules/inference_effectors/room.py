# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Служебная комната одного вызова эффектора (арх §9.1–§9.3): проверки до комнаты → комната с агентом без роли и
прав, мета `service_room` и `effector_service` той же операцией → ждущий в реестре → регулировка модели → «может ли
инференс обслужить» → промпт и чанки одной атомарной операцией → ожидание конца генерации по публичным событиям
инференса на секундомере ядра → `finally`: ждущий снят, комната снесена.

Ответ засчитывается, только если его сообщение лежит в ленте ниже нашего последнего сообщения: генерация, которую
разбудило что-то постороннее до переспроса, за ответ на переспрос не сойдёт."""
from kernel.clock import ClockWaitAbandonedError
from kernel.entities.activity import AgentActivityParams
from kernel.activities.errors import MessageNotFoundError
from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import AgentActivityId, Identifier, IdentifierError
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.modules import FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
from kernel.multimodal import EffectorExecutionError, EffectorInputError
from modules.inference_effectors import state
from sync.async_floor import AsyncManualResetEvent
from sync.collections_concurrent import ConcurrentQueue

INFERENCE = 'inference'
ADJUST = 'inference_adjust'
PROVIDER_FOR = 'inference_get_provider_for'
CAN_SERVE = 'inference_can_serve'
SAME_AS_TARGET = 'same_as_target'
FIT_CONTEXT_WINDOW = 'inference.fit_context_window'
#: Мета комнаты (реестр 120, арх §15).
SERVICE_ROOM_KEY = 'service_room'
EFFECTOR_SERVICE_KEY = 'effector_service'
TYPE_KEY = 'type'
TYPE_SYSTEM = 'system'
#: Цель `same_as_target` — агентная активность (у других модели нет).
ACTIVITY_KINDS = (AgentActivityId,)
#: Чанки ответа модели: поле инференса (арх инференса, `inference.field`) — текст ответа только `content`.
FIELD_KEY = 'inference.field'
#: Подпись отправителя инференса: на сообщении — без подписи (ключ реестра 120, пишут все, кто кладёт не-реплику).
HIDE_FROM_KEY = 'inference.hide_from'
FIELD_CONTENT = 'content'
COMPLETED = 'completed'
INTERRUPTED = 'interrupted'


class Waiter:
    """Ждущий вызов: исходы генераций его агента в очереди (порядок прихода) и событие «что-то пришло». Пишут
    обработчики публичных событий инференса, читает только сам вызов."""

    def __init__(self, agent_id):
        self.agent_id = agent_id
        self.event = AsyncManualResetEvent(f'inference_effectors.waiter.{agent_id.value}')
        self.outcomes = ConcurrentQueue(f'inference_effectors.outcomes.{agent_id.value}')
        self.after = None                   # id последнего нашего сообщения в ленте агента

    def put(self, outcome):
        self.outcomes.enqueue(outcome)
        self.event.set()


class CallFailure(EffectorExecutionError):
    """Причина публичного события инференса доступна вызывающему как значение."""

    def __init__(self, message, reason):
        super().__init__(message)
        self.reason = reason


class ContextOverflow(EffectorInputError):
    """Вход превышает окно; вызывающий может повторить запрос с меньшей пачкой."""

    reason = 'context_window'


def failure(text):
    return EffectorExecutionError(text)


def _check_before(ctx):
    """§9.1: мир не на паузе, главная комната поднята, инференс загружен."""
    if ctx.kernel_is_world_paused_atomic():
        raise failure('система на паузе: модель сейчас не отвечает')
    if ctx.kernel_get_main_room_atomic() is None:
        raise failure('система ещё не готова: главная комната не поднята')
    if not ctx.kernel_module_exists_atomic(INFERENCE):
        raise failure('модели в системе нет: модуль инференса не загружен')


def _function(ctx, name, function_class):
    """Обязательная процедура вызова (навык `modules` §9, шаг 2): функция есть с ожидаемым классом."""
    if not any(info.name == name and info.function_class == function_class
               for info in ctx.kernel_get_module_public_functions_atomic(INFERENCE)):
        raise failure(f'у модуля инференса нет функции {name} нужного класса')


def _adjustments(ctx, model_selector, target_activity_id):
    """Регулировка модели агенту (§9.2 п.3): словарь — как есть; `same_as_target` — провайдер и модель, которые
    инференс выбирает агенту-цели сейчас; цели нет или она не агент — умолчание инференса (`None`)."""
    if isinstance(model_selector, dict):
        return dict(model_selector) or None
    if model_selector is None:
        return None
    if model_selector != SAME_AS_TARGET:
        raise failure(f'model_selector — «{SAME_AS_TARGET}» или словарь регулировок, получено {model_selector!r}')
    if not target_activity_id:
        return None
    try:
        target = Identifier.parse(target_activity_id.strip(), expected=ACTIVITY_KINDS)
    except IdentifierError:
        raise failure(f'target_activity_id — id активности, получено {target_activity_id!r}') from None
    if ctx.kernel_find_activity_atomic(target) is None:
        return None
    _function(ctx, PROVIDER_FOR, FUNCTION_NON_ATOMIC)
    try:
        picked = ctx.kernel_call_module_function_non_atomic(INFERENCE, PROVIDER_FOR, target)
    except ValueError:
        return None                          # цель — не агент: умолчание инференса
    if not picked.get('provider'):
        return None
    changes = {'provider': picked['provider']}
    if picked.get('model'):
        changes['target_model'] = picked['model']
    return changes


def _chunks_of(input):
    chunks = list(input) if isinstance(input, (list, tuple)) else [input]
    if not chunks:
        raise failure('вход пуст: модели нечего показать')
    return chunks


def _messages(ctx, room_id, system_prompt, chunks):
    """Промпт (`type=system`) и сообщения с копиями чанков входа по `[messages].chunks_per_message` — автор комната:
    на собственные реплики агент не отвечает. Копия чанка — дверью ядра: тот же блок, байты не копируются; исходный
    чанк остаётся в своей ленте. Сообщения входа — с `inference.hide_from`: это задание, а не реплика собеседника."""
    prompt = Message((TextChunk(system_prompt),), author=room_id)
    prompt.meta.set(AREA_GLOBAL, TYPE_KEY, TYPE_SYSTEM)
    size = state.SETTINGS.messages.chunks_per_message
    copies = [ctx.kernel_copy_chunk_atomic(chunk) for chunk in chunks]
    inputs = [Message(tuple(copies[start:start + size]), author=room_id) for start in range(0, len(copies), size)]
    for message in inputs:
        # Вход — задание, а не реплика собеседника: без подписи «From: room_…» (ТЗ «Порядок 04.11» §6 п.5).
        message.meta.set(AREA_GLOBAL, HIDE_FROM_KEY, True)
    return [prompt] + inputs


def _message(ctx, agent_id, message_id):
    """Живое сообщение ленты агента либо `None` (инференс удалил пустой ответ)."""
    if message_id is None:
        return None
    try:
        return ctx.kernel_get_message_atomic(agent_id, message_id)
    except MessageNotFoundError:
        return None


def _answer_text(message):
    """Текст ответа модели: чанки поля `content` подряд."""
    parts = []
    for chunk in message.chunks_non_atomic():
        found, field = chunk.meta.find_visible(FIELD_KEY)
        if hasattr(chunk, 'text') and (not found or field == FIELD_CONTENT):
            parts.append(chunk.text)
    return ''.join(parts)


def _below(ctx, agent_id, after, message_id):
    """Лежит ли сообщение ответа в ленте ниже нашего последнего сообщения."""
    ids = [message.id for message in ctx.kernel_get_feed_snapshot_non_atomic(agent_id).messages]
    return after in ids and message_id in ids and ids.index(message_id) > ids.index(after)


class Call:
    """Один вызов эффектора: служебная комната, ожидание ответа, переспросы — в той же ленте."""

    def __init__(self, ctx, name):
        self.ctx = ctx
        self.name = name
        self.room_id = None
        self.agent_id = None
        self.waiter = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        ctx = self.ctx
        if self.agent_id is not None:
            state.WAITERS.try_remove(self.agent_id.value)
        if self.room_id is not None and ctx.is_alive and ctx.kernel_find_activity_atomic(self.room_id) is not None:
            await ctx.kernel_delete_activity_async(self.room_id, cancel=True)
        return False

    async def ask_async(self, input, system_prompt, model_selector, target_activity_id, *, fit_context_window=False):
        """Комната, промпт и чанки, ожидание первого ответа → текст ответа (`None` — ответ пуст)."""
        ctx = self.ctx
        if not isinstance(system_prompt, str) or not system_prompt.strip():
            raise failure('system_prompt пуст: модели нечего велеть')
        chunks = _chunks_of(input)
        _check_before(ctx)
        _function(ctx, ADJUST, FUNCTION_ATOMIC)
        _function(ctx, CAN_SERVE, FUNCTION_NON_ATOMIC)
        changes = _adjustments(ctx, model_selector, target_activity_id)
        self.room_id = ctx.kernel_create_agent_room_atomic(
            None, AgentActivityParams(), 'local',
            ((AREA_GLOBAL, SERVICE_ROOM_KEY, True), (AREA_SEMILOCAL, EFFECTOR_SERVICE_KEY, True)))
        self.agent_id = ctx.kernel_find_activity_atomic(self.room_id).root_id
        self.waiter = Waiter(self.agent_id)
        state.WAITERS.set(self.agent_id.value, self.waiter)
        if changes:
            try:
                ctx.kernel_call_module_function_atomic(INFERENCE, ADJUST, self.agent_id, changes)
            except ValueError as error:
                raise failure(f'model_selector: {error}') from None
        ok, reason = ctx.kernel_call_module_function_non_atomic(INFERENCE, CAN_SERVE, self.agent_id)
        if not ok:
            raise failure(f'инференс не может ответить: {reason}')
        if fit_context_window:
            agent = ctx.kernel_get_activity_atomic(self.agent_id)
            agent.meta.set(AREA_GLOBAL, FIT_CONTEXT_WINDOW, True)
        messages = _messages(ctx, self.room_id, system_prompt, chunks)
        self.waiter.after = messages[-1].id
        ctx.kernel_add_multi_messages_atomic(tuple((self.agent_id, message) for message in messages))
        return await self._wait_async(require_complete=fit_context_window)

    async def reask_async(self, text):
        """Переспрос в ту же ленту того же агента (автор — комната, без подписи отправителя) → текст ответа (`None` —
        ответ пуст)."""
        message = Message((TextChunk(text),), author=self.room_id)
        message.meta.set(AREA_GLOBAL, HIDE_FROM_KEY, True)
        self.waiter.event.clear()
        self.waiter.after = message.id
        self.ctx.kernel_add_message_atomic(self.agent_id, message)
        return await self._wait_async()

    async def _wait_async(self, *, require_complete=False):
        ctx = self.ctx
        waiter = self.waiter
        timeout = state.SETTINGS.limits.answer_timeout_sec
        stopwatch = ctx.kernel_create_stopwatch_atomic(timeout)
        agent_id = self.agent_id
        while True:
            try:
                arrived = await stopwatch.wait_async(waiter.event,
                                                     sanity=lambda: ctx.kernel_find_activity_atomic(agent_id) is not None)
            except ClockWaitAbandonedError:
                raise failure('служебная комната исчезла до ответа модели') from None
            if not arrived:
                raise failure(f'модель не ответила за {timeout} с')
            waiter.event.clear()
            while True:
                found, outcome = waiter.outcomes.try_dequeue()
                if not found:
                    break
                kind, message_id, details = outcome
                if kind == INTERRUPTED:
                    reason = details.get('reason')
                    estimate = details.get('context_fit')
                    message = f'ответ модели оборван: {reason}'
                    if estimate:
                        message += f' ({estimate})'
                    if reason == ContextOverflow.reason:
                        raise ContextOverflow(message)
                    raise CallFailure(message, reason)
                message = _message(ctx, agent_id, message_id)
                if message is not None and not _below(ctx, agent_id, waiter.after, message_id):
                    continue
                if require_complete and details:
                    raise CallFailure('модель исчерпала лимит генерации', 'output_limit_reached')
                return _answer_text(message) if message is not None else None
