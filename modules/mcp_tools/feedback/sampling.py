# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Запрос сервера к модели — `sampling/createMessage` (концепт «Обратная связь»; арх «Обратная связь», §8б, §15, §16).

Комната нулевого уровня вложенности (без эмиттера) с одной агентной активностью **без прав на тулы**; запрос сервера
текстом — сообщением от имени комнаты после регулировки (на собственные реплики агент не отвечает, а регулировка
должна стоять до начала генерации). Длина ответа ограничена регулировкой инференса
(`inference_adjust`, параметр `max_tokens_per_answer`; не больше `[sampling].max_tokens_per_answer` и `maxTokens`
запроса). Конец ответа — переход флага стрима `inference.token_receiving` true→false у сообщения агента
(синхронный обработчик `on_meta_changed` будит ждущего). Ответ уходит серверу, комната сносится. Мета комнаты
`mcp_sampling=true` — по ней после загрузки снимка сносятся сироты (адресат-сессия не пережила восстановление).

Отказ серверу (ответ-ошибка, код `-1` — «запрос отклонён» спеки):
- мир на паузе — исполнить нельзя, копить опасно (арх §8б);
- нет модуля инференса (мягкая зависимость) — возможность `sampling` клиент тогда и не объявляет;
- лимиты обратной связи (`feedback.limits`, вид `llm`);
- главная комната ещё не поднята — параллельную корневую раньше неё создавать нельзя (навык `modules` §12а);
- модель не ответила в срок `[sampling].timeout_sec` или ответ длиннее `[limits].max_llm_answer_len`.

Мультимодальные части запроса (картинки, звук) модели пока не передаются — в тексте запроса их место отмечено.
"""
from kernel.clock import ClockWaitAbandonedError
from kernel.entities.activity import AgentActivityParams
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.modules import FUNCTION_ATOMIC
from modules.mcp_tools import state
from modules.mcp_tools.feedback import limits
from modules.mcp_tools.servers.connection import RequestRefused
from sync.async_floor import AsyncManualResetEvent

INFERENCE = 'inference'
ADJUST = 'inference_adjust'
MAX_TOKENS = 'max_tokens_per_answer'
TOKEN_RECEIVING = 'inference.token_receiving'
USAGE = 'inference.usage'
#: Мета комнаты запроса к модели (реестр 120, арх §15).
SAMPLING_META = 'mcp_sampling'
#: Код ответа-ошибки «запрос отклонён» (спека MCP «Client Features → Sampling → Error Handling»).
REJECTED = -1
#: Событие правки меты сообщения: по нему видно конец ответа агента.
META_CHANGED = 'after_kernel_change_message_meta_atomic'


def inference_available(ctx):
    """Обязательная процедура вызова (навык `modules` §9, шаги 1–2): модуль инференса загружен и функция регулировки
    есть с ожидаемым классом."""
    if not ctx.kernel_module_exists_atomic(INFERENCE):
        return False
    return any(info.name == ADJUST and info.function_class == FUNCTION_ATOMIC
               for info in ctx.kernel_get_module_public_functions_atomic(INFERENCE))


def _content_text(content):
    blocks = content if isinstance(content, list) else [content]
    out = []
    for block in blocks:
        if isinstance(block, dict) and block.get('type') == 'text' and isinstance(block.get('text'), str):
            out.append(block['text'])
        elif isinstance(block, dict):
            out.append(f'[{block.get("type", "?")}: не передано модели]')
    return '\n'.join(out)


def prompt_text(params):
    """Запрос сервера → текст первого сообщения агента."""
    parts = []
    system = params.get('systemPrompt')
    if isinstance(system, str) and system.strip():
        parts.append(f'System: {system.strip()}')
    for message in params.get('messages') or ():
        if isinstance(message, dict):
            role = message.get('role') if isinstance(message.get('role'), str) else 'user'
            parts.append(f'{role.capitalize()}: {_content_text(message.get("content"))}')
    return '\n\n'.join(parts)


def on_meta_changed(payload):
    """Синхронный обработчик правки меты сообщения: ответ агента запроса к модели дописан — разбудить ждущего."""
    waits = state.SAMPLING_WAITS
    if waits is None:
        return None
    found, event = waits.try_get(payload.activity_id.value)
    if not found or payload.message.author != payload.activity_id:
        return None
    if any(change.name == TOKEN_RECEIVING and change.old is True and change.new is not True
           for change in payload.meta_changes):
        event.set()
    return None


def _answer(ctx, agent_id):
    """Последнее сообщение агента с текстом → (текст, модель)."""
    for message in reversed(ctx.kernel_get_feed_snapshot_non_atomic(agent_id).messages):
        if message.author != agent_id:
            continue
        text = ''.join(chunk.text for chunk in message.chunks if hasattr(chunk, 'text'))
        if text.strip():
            usage = next((value for key, value in message.meta if key.name == USAGE), None)
            model = usage.get('model') if isinstance(usage, dict) else None
            return text, model
    return None, None


async def on_create_message(connection, request):
    """Обработчик запроса `sampling/createMessage` → результат спеки (`role`, `content`, `model`, `stopReason`)."""
    ctx = connection.ctx
    settings = connection.settings
    params = request.params or {}
    text = prompt_text(params)
    await connection.inhibit_async(limits.LLM)
    try:
        connection.limiter.check(limits.LLM, len(text), settings.limits.max_llm_request_len)
    except limits.Refused as refused:
        raise RequestRefused(REJECTED, refused.reason) from None
    if ctx.kernel_is_world_paused_atomic():
        raise RequestRefused(REJECTED, 'система на паузе: запрос к модели сейчас не исполняется')
    if not inference_available(ctx):
        raise RequestRefused(REJECTED, 'модели в системе нет (модуль инференса не загружен)')
    if ctx.kernel_get_main_room_atomic() is None:
        raise RequestRefused(REJECTED, 'система ещё не готова: главная комната не поднята')
    if not text.strip():
        raise RequestRefused(REJECTED, 'запрос к модели пуст')
    limit = settings.sampling.max_tokens_per_answer
    asked = params.get('maxTokens')
    if isinstance(asked, int) and not isinstance(asked, bool) and 0 < asked < limit:
        limit = asked
    event = AsyncManualResetEvent(f'mcp_tools.sampling.{connection.server.name}')
    room_id = ctx.kernel_create_agent_room_atomic(None, AgentActivityParams(), 'local',
                                                  ((AREA_SEMILOCAL, SAMPLING_META, True),))
    try:
        agent_id = ctx.kernel_find_activity_atomic(room_id).root_id
        # Порядок: регулировка → ожидание → запрос. Запрос — сообщением от имени комнаты (не агента: на свои реплики
        # агент не отвечает), и генерация начинается уже с лимитом ответа.
        ctx.kernel_call_module_function_atomic(INFERENCE, ADJUST, agent_id, {MAX_TOKENS: limit})
        state.SAMPLING_WAITS.set(agent_id.value, event)
        ctx.kernel_add_message_atomic(agent_id, Message((TextChunk(text),), author=room_id))
        try:
            arrived = await ctx.kernel_create_stopwatch_atomic(settings.sampling.timeout_sec).wait_async(
                event, sanity=lambda: ctx.kernel_find_activity_atomic(agent_id) is not None)
        except ClockWaitAbandonedError:
            raise RequestRefused(REJECTED, 'агент запроса к модели исчез до ответа') from None
        finally:
            state.SAMPLING_WAITS.try_remove(agent_id.value)
        if not arrived:
            raise RequestRefused(REJECTED, f'модель не ответила за {settings.sampling.timeout_sec} с')
        answer, model = _answer(ctx, agent_id)
        if answer is None:
            raise RequestRefused(REJECTED, 'модель ответила пусто')
        cap = settings.limits.max_llm_answer_len
        if cap and len(answer) > cap:
            raise RequestRefused(REJECTED, f'ответ модели длиннее {cap} символов')
        return {'role': 'assistant', 'content': {'type': 'text', 'text': answer}, 'model': model or 'unknown',
                'stopReason': 'endTurn'}
    finally:
        if ctx.is_alive and ctx.kernel_find_activity_atomic(room_id) is not None:
            await ctx.kernel_delete_activity_async(room_id, cancel=True)
