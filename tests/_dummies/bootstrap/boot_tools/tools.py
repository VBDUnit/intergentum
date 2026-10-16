# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы-корни стенда бутстрапа: ответ, эхо входа (проекция и фильтр эха), упрямец (не слушает отмену), автор чужих
сообщений (наружу уходит только написанное корневой)."""
import asyncio

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message, ServiceAuthor
from modules.boot_tools import state

DESCRIPTION = {'ru': 'тул стенда бутстрапа', 'en': 'bootstrap stand tool'}
#: Квант опроса ленты (фикстура).
QUANTUM = 0.02


def _argument(name):
    from kernel.tools import ToolArgument
    return ToolArgument(name, 'text', {'ru': f'аргумент {name}', 'en': f'argument {name}'})


async def boot_answer(text):
    return f'ответ: {text}'


def _text(message):
    return ''.join(chunk.text for chunk in message.chunks_non_atomic() if hasattr(chunk, 'text'))


async def _echo_loop(skip_existing=False):
    """Эхо каждого сообщения от `stdin` в ленте своей активности; «стоп» — конец исполнения. `skip_existing` —
    продолжение после загрузки снимка: что лежало в ленте до него, уже отвечено."""
    ctx = state.CTX
    me = ctx.kernel_get_current_activity_atomic().id
    seen = ctx.kernel_get_feed_length_atomic(me) if skip_existing else 0
    while True:
        length = ctx.kernel_get_feed_length_atomic(me)
        while seen < length:
            message = ctx.kernel_get_message_at_atomic(me, seen)
            seen += 1
            if message.author is not ServiceAuthor.STDIN:
                continue
            text = _text(message)
            if text == 'стоп':
                return 'пока'
            ctx.kernel_add_message_atomic(me, Message((TextChunk(f'эхо: {text}'),)))
        await asyncio.sleep(QUANTUM)


async def boot_echo():
    return await _echo_loop()


async def boot_batch():
    """Пачка из двух сообщений в свою ленту одной операцией: выход проекции обязан отдать обе (1.15ж, пакет 1.5)."""
    ctx = state.CTX
    me = ctx.kernel_get_current_activity_atomic().id
    ctx.kernel_add_multi_messages_atomic(((me, Message((TextChunk('пачка 1'),))), (me, Message((TextChunk('пачка 2'),)))))
    return 'готово'


#: Прощание фикстуры на её стадии подготовки к выгрузке (стенд 1.15ж, пакет 1.18: уходит наружу — писатель бутстрапа жив).
FAREWELL = 'прощай'


async def boot_flood(count):
    """Корень-залп: `count` сообщений в свою ленту одной пачкой (очередь вывода проекции заведомо не пуста, когда
    приходит сигнал остановки), дальше — эхо, чтобы корень жил до сигнала."""
    ctx = state.CTX
    me = ctx.kernel_get_current_activity_atomic()
    state.ROOM = me.room_id
    ctx.kernel_add_multi_messages_atomic(tuple((me.id, Message((TextChunk(f'залп {index}'),)))
                                               for index in range(1, int(count) + 1)))
    return await _echo_loop()


def farewell():
    """Со стадии подготовки к выгрузке фикстуры: последнее сообщение умирающего модуля — в ленту комнаты корня от
    имени корневой (наружу уходит только написанное ею), если комната ещё жива; писатель бутстрапа к этому моменту
    ещё работает (бутстрап выгружается последним)."""
    ctx, room = state.CTX, state.ROOM
    if room is not None and ctx.kernel_activity_exists_atomic(room):
        root = ctx.kernel_get_activity_atomic(room).root_id
        ctx.kernel_add_message_atomic(room, Message((TextChunk(FAREWELL),), author=root))


async def boot_stubborn():
    """Корень, который не слушает отмену: эхо до «стоп», отмена — проглатывается (только фикстура: снос комнаты
    по таймауту отмены — единственный выход)."""
    while True:
        try:
            return await _echo_loop()
        except asyncio.CancelledError:
            continue


#: Сообщение чужого автора в ленте корневой: наружу не уходит.
FOREIGN = 'чужое-1992'
#: Сообщение самой корневой следом: уходит — шлагбаум, после которого «чужого» уже не будет.
OWN = 'своё-0905'


async def boot_foreign():
    """В свою ленту — сообщение от имени комнаты (чужой автор), затем своё; дальше эхо до «стоп»."""
    ctx = state.CTX
    me = ctx.kernel_get_current_activity_atomic()
    ctx.kernel_add_message_atomic(me.id, Message((TextChunk(FOREIGN),), author=me.room_id))
    ctx.kernel_add_message_atomic(me.id, Message((TextChunk(OWN),)))
    return await _echo_loop()


#: Правки корня у ребёнка (ТЗ 1.15и, пакет А): черновик правится в чистовик, временное удаляется — родитель видит итог.
DRAFT = 'черновик-1992'
CLEAN = 'чистовик-0905'
TEMPORARY = 'временное-905'
#: Команда входа: корень сообщает тексты входа (от `stdin`) в порядке ленты — так родитель видит свои правки у ребёнка.
SHOW = 'покажи'
SHOWN = 'видно: '


async def boot_edits():
    """Черновик → правка в чистовик; временное → удалено; дальше эхо, а на «покажи» — тексты входа одной строкой."""
    ctx = state.CTX
    me = ctx.kernel_get_current_activity_atomic().id
    draft = Message((TextChunk(DRAFT),))
    ctx.kernel_add_message_atomic(me, draft)
    ctx.kernel_replace_or_add_message_atomic(me, draft.id, Message((TextChunk(CLEAN),)))
    temporary = Message((TextChunk(TEMPORARY),))
    ctx.kernel_add_message_atomic(me, temporary)
    ctx.kernel_remove_message_atomic(me, temporary.id)
    answered = set()
    while True:
        for message in ctx.kernel_get_feed_messages_non_atomic(me):
            if message.author is not ServiceAuthor.STDIN or message.id in answered:
                continue
            answered.add(message.id)
            text = _text(message)
            if text == 'стоп':
                return 'пока'
            if text == SHOW:
                inputs = [_text(m) for m in ctx.kernel_get_feed_messages_non_atomic(me)
                          if m.author is ServiceAuthor.STDIN]
                ctx.kernel_add_message_atomic(me, Message((TextChunk(SHOWN + '|'.join(inputs)),)))
            else:
                ctx.kernel_add_message_atomic(me, Message((TextChunk(f'эхо: {text}'),)))
        await asyncio.sleep(QUANTUM)


async def _resumed_echo():
    return await _echo_loop(skip_existing=True)


def restore_body(tool_name):
    """Тело продолжения после загрузки снимка по имени тула (`None` — продолжения нет): эхо слушает ленту с места
    восстановления."""
    if tool_name in ('boot_echo', 'boot_stubborn'):
        return _resumed_echo
    return None


def cold_body_bytes(size):
    """Детерминированное тело заданной длины (стенд 1.15е сверяет его на стороне родителя)."""
    return bytes(((index * 19) + 92) % 256 for index in range(int(size)))


async def boot_cold_body(size):
    """Корень с холодным бинарным телом в ленте (стенд 1.15е §2.8–2.9): тело уезжает родителю зеркалом (между
    процессами одной машины — файлом по ссылке под удержанием), остаётся у ребёнка холодным (в кадре ребёнка — отложенное
    тело, родитель читает его окнами по запросам); дальше — эхо, «стоп» — конец."""
    ctx = state.CTX
    me = ctx.kernel_get_current_activity_atomic().id
    chunk = ctx.kernel_create_binary_chunk_from_bytes_atomic(cold_body_bytes(size), extension='bin', want_cold=True)
    while chunk.temperature != 'cold':
        await asyncio.sleep(QUANTUM)
    ctx.kernel_add_message_atomic(me, Message((chunk,)))
    ctx.kernel_add_message_atomic(me, Message((TextChunk('тело положено'),)))
    return await _echo_loop()


def register_tools(ctx):
    ctx.kernel_register_tool_atomic('boot_answer', boot_answer, DESCRIPTION, (_argument('text'),), default_timeout=0)
    ctx.kernel_register_tool_atomic('boot_echo', boot_echo, DESCRIPTION, (), default_timeout=0)
    ctx.kernel_register_tool_atomic('boot_stubborn', boot_stubborn, DESCRIPTION, (), default_timeout=0)
    ctx.kernel_register_tool_atomic('boot_foreign', boot_foreign, DESCRIPTION, (), default_timeout=0)
    ctx.kernel_register_tool_atomic('boot_batch', boot_batch, DESCRIPTION, (), default_timeout=0)
    ctx.kernel_register_tool_atomic('boot_edits', boot_edits, DESCRIPTION, (), default_timeout=0)
    ctx.kernel_register_tool_atomic('boot_flood', boot_flood, DESCRIPTION, (_argument('count'),), default_timeout=0)
    ctx.kernel_register_tool_atomic('boot_cold_body', boot_cold_body, DESCRIPTION, (_argument('size'),),
                                    default_timeout=0)


async def boot_write_global(name, value):
    """Глобальная переменная из ребёнка (у контейнера — своё хранилище: родителю она доезжает волной зеркала)."""
    state.CTX.kernel_global_set_atomic(name, value)
    return 'записано'


async def boot_wait_global(name):
    """Дождаться глобальной (слепок при старте или волна зеркала от родителя) — ответ со значением."""
    ctx = state.CTX
    while True:
        found, value = ctx.kernel_global_try_get_atomic(name)
        if found:
            return f'глобальная: {value}'
        await asyncio.sleep(QUANTUM)


def register_global_tools(ctx):
    ctx.kernel_register_tool_atomic('boot_write_global', boot_write_global, DESCRIPTION,
                                    (_argument('name'), _argument('value')), default_timeout=0)
    ctx.kernel_register_tool_atomic('boot_wait_global', boot_wait_global, DESCRIPTION, (_argument('name'),),
                                    default_timeout=0)
