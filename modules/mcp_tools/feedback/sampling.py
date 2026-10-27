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

Картинки и звук запроса едут в сообщении агенту бинарными чанками с подсказкой типа; показать ли их модели — решает
инференс по политикам контент-модулей (модуль MCP о типах контента не знает).
"""
from kernel.clock import ClockWaitAbandonedError
from kernel.entities.activity import AgentActivityParams
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.modules import FUNCTION_ATOMIC
from kernel.notifications import SEVERITY_WARNING
from modules.mcp_tools import state
from modules.mcp_tools.feedback import limits
from modules.mcp_tools.lib.mcpwire import content as wire_content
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


#: Виды блоков запроса к модели, которые едут бинарным чанком (спека: `image`, `audio` — `data` base64 + `mimeType`).
BINARY_BLOCKS = ('image', 'audio')


def prompt_parts(params):
    """Запрос сервера → части первого сообщения агента по порядку: строки текста и тройки
    `('binary', base64, mimeType)` для картинок и звука. Роль — подписью перед содержимым сообщения."""
    parts = []
    system = params.get('systemPrompt')
    if isinstance(system, str) and system.strip():
        parts.append(f'System: {system.strip()}')
    for message in params.get('messages') or ():
        if not isinstance(message, dict):
            continue
        role = message.get('role') if isinstance(message.get('role'), str) else 'user'
        content = message.get('content')
        blocks = content if isinstance(content, list) else [content]
        parts.append(f'{role.capitalize()}:')
        for block in blocks:
            if not isinstance(block, dict):
                continue
            kind = block.get('type')
            if kind == 'text' and isinstance(block.get('text'), str):
                parts.append(block['text'])
            elif kind in BINARY_BLOCKS and isinstance(block.get('data'), str):
                parts.append(('binary', block['data'], block.get('mimeType') if isinstance(block.get('mimeType'), str)
                              else None))
            else:
                parts.append(f'[{kind or "?"}: не передано модели]')
    return parts


def prompt_text(parts):
    """Текстовая часть запроса — для лимита длины и проверки «не пуст»."""
    return '\n'.join(part for part in parts if isinstance(part, str))


def prompt_chunks(ctx, server, parts, limit):
    """Части → чанки сообщения: соседние строки — один текстовый чанк, картинка и звук — бинарный чанк с подсказкой
    типа из `mimeType` (показать ли его модели — решает инференс по политикам контент-модулей). Блок больше `limit`
    байт — текстовая заглушка и WARNING `mcp_tools.binary_dropped`."""
    chunks, text = [], []

    def flush():
        if text:
            chunks.append(TextChunk('\n'.join(text)))
            text.clear()
    for part in parts:
        if isinstance(part, str):
            text.append(part)
            continue
        _, data, mime_type = part
        size = wire_content.decoded_size(data)
        if size > limit:
            ctx.kernel_notify_atomic(SEVERITY_WARNING, 'mcp_tools.binary_dropped',
                                     f'сервер MCP {server!r}: вложение запроса к модели {size} байт сверх {limit}')
            text.append(f'[вложение {size} байт отброшено: сверх лимита]')
            continue
        flush()
        hint = ctx.kernel_normalize_type_hint_atomic(mime_type) if mime_type else None
        chunks.append(ctx.kernel_create_binary_chunk_from_bytes_atomic(wire_content.decode_base64(data), type_hint=hint))
    flush()
    return tuple(chunks)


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
    parts = prompt_parts(params)
    text = prompt_text(parts)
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
        chunks = prompt_chunks(ctx, connection.server.name, parts, settings.limits.max_binary_in_bytes)
        ctx.kernel_add_message_atomic(agent_id, Message(chunks, author=room_id))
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
