# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Файлы для тулов модуля (решение владельца 02.11): аргумент `path` — взять звук или видео с диска, `dest` — записать
результат на диск. Сам тул файлы не читает и не пишет: он **вызывает тулы модуля файлов** (`read_binary_file`,
`write_binary_file`) так, как положено, — печатью вызова в свою ленту (генератор текста ядра + дверь добавления
сообщения); дальше эмерджентность (концепт 110 §4 «тул-в-туле»): распознаватель заводит ребёнка и слот под вызовом,
пересылка кладёт в слот последнее сообщение ребёнка.

Права на файловый тул тул кладёт себе **слабыми** (`extended_tool`) — сообщениями модуля ролей
(`roles_build_rights(…, strong=False)`, обязательная процедура 060): слабое право действует только в паре с сильным
правом выше по родословной (у агента, который позвал тул), и ограничения обоих пересекаются по «И» (110 §8). Агент без
права читать файл не прочтёт его и через этот тул; запреты ищутся вверх по родословной сами.

Ограничения слабого права — реальные, по смыслу вызова (решение владельца 02.11: «безобидных аргументов не бывает»,
«всегда истина» в правах запрещено): путь — ровно тот, что передаёт тул (`str.value_in`), вложение записи — ровно один
бинарный чанк ровно его размера. Дерево собирается структурой и печатается писателем строгого YAML ядра — путь с
двоеточием или скобкой не ломает разметку.

Ждать заполнения слота — секундомером ядра квантами (пауза мира срок не двигает), с проверкой «ещё жив»; сам срок —
таймаут тула (ядро)."""
from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.message import Message
from kernel.modules.model import FUNCTION_ASYNC
from kernel.tools.texts import FIRST_MESSAGE
from modules.video_audio import state, texts
from sync.async_floor import AsyncManualResetEvent

ROLES = 'roles'
BUILD_RIGHTS = 'roles_build_rights'
READ = 'read_binary_file'
WRITE = 'write_binary_file'
ANSWER_KEY = 'answer'
REFUSED_KEY = 'recognizer.refused'
#: Квант ожидания слота, секунды.
QUANTUM = 0.5


class FileRefusal(Exception):
    """Файловый тул отказал или не запустился: текст для агента."""


def _exact_path(path):
    return {'assert': 'str.value_in', 'values': [path], 'case_sensitive': True}


def _exact_chunk(chunk):
    if isinstance(chunk, BinaryChunk):
        inner = {'assert': 'chunk.is_binary_with_size_in_range', 'min': chunk.size, 'max': chunk.size}
    else:
        inner = {'assert': 'chunk.is_text_with_length_in_range', 'min': len(chunk.text), 'max': len(chunk.text)}
    return {'assert': 'chunk.each_asserts', 'min': 1, 'max': 1, 'inner': inner}


def constraints(path, chunk=None):
    """Ограничения слабого права на вызов: `{аргумент: дерево}` — только для передаваемых аргументов."""
    trees = {'path': _exact_path(path)}
    if chunk is not None:
        trees['content'] = _exact_chunk(chunk)
    return trees


async def _grant_weak(me, tool, trees):
    """Слабое право на файловый тул в свою ленту — на этот вызов: ограничение у каждого передаваемого аргумента."""
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic(ROLES):
        raise FileRefusal(texts.text('no_files_door', tool=tool))
    functions = {item.name: item for item in ctx.kernel_get_module_public_functions_atomic(ROLES)}
    found = functions.get(BUILD_RIGHTS)
    if found is None or found.function_class != FUNCTION_ASYNC:
        raise FileRefusal(texts.text('no_files_door', tool=tool))
    right = {'tool': tool, 'arguments': {name: {'constraint': ctx.kernel_dump_strict_yaml_non_atomic(tree)}
                                         for name, tree in trees.items()}}
    for message in await ctx.kernel_call_module_function_async(ROLES, BUILD_RIGHTS, [right], False):
        me.feed.add_message_atomic(message)


def _meta(snapshot, name):
    """Значение ключа меты снимка сообщения по видимому имени (снимок несёт пары «ключ, значение»)."""
    for key, value in snapshot.meta:
        if key.name == name:
            return value
    return None


def _answer_after(me, call_id):
    """Сообщение-ответ под вызовом (слот или заполненный отказ) — снимком; нет — `None`."""
    messages = me.feed.snapshot_non_atomic().messages
    ids = [message.id for message in messages]
    if call_id not in ids:
        return None
    for message in messages[ids.index(call_id) + 1:]:
        if _meta(message, ANSWER_KEY) is True:
            return message
    return None


async def call_tool(tool, arguments, chunks=(), trees=None):
    """Вызвать файловый тул из тела тула модуля → чанки его ответа. `arguments` — пары «имя, текст»; `chunks` —
    вложения вызова (идут в сообщение за текстом вызова, аргумент называет их видимым именем); `trees` — ограничения
    слабого права по аргументам (`constraints`)."""
    ctx = state.CTX
    me = ctx.kernel_get_current_activity_atomic()
    await _grant_weak(me, tool, trees)
    text = ctx.kernel_generate_tool_call_text_atomic(tool, tuple(arguments))
    call_id = me.feed.add_message_atomic(Message((TextChunk(text), *chunks), author=me.id))
    event = AsyncManualResetEvent(name='video_audio.file_call')
    while True:
        answer = _answer_after(me, call_id)
        if answer is not None and (_meta(answer, REFUSED_KEY) is True or answer.chunks):
            break
        await ctx.kernel_create_stopwatch_atomic(QUANTUM).wait_async(event)
    if _meta(answer, REFUSED_KEY) is True:
        raise FileRefusal(_text_of(answer) or texts.text('file_tool_failed', tool=tool, error='—'))
    return answer.chunks


def _text_of(message):
    return ' '.join(chunk.text for chunk in message.chunks if isinstance(chunk, TextChunk)).strip()


async def read(path):
    """Файл → бинарный чанк (холодный, привязанный к файлу: так его создаёт модуль файлов)."""
    chunks = await call_tool(READ, (('path', path),), trees=constraints(path))
    binary = [chunk for chunk in chunks if isinstance(chunk, BinaryChunk)]
    if not binary:
        raise FileRefusal(' '.join(chunk.text for chunk in chunks if isinstance(chunk, TextChunk)).strip()
                          or texts.text('file_tool_failed', tool=READ, error='—'))
    return binary[0]


def _echo(words, tool):
    """Ответ — эхо аргументов вызова: тело файлового тула ничего не вернуло (у `write_binary_file` так по канону —
    «void»), последним в его ленте осталось первое сообщение ядра «тул вызван с аргументами» — значит, записано."""
    return any(words.startswith(bank['header'].format(name=tool)) for bank in FIRST_MESSAGE.values())


async def write(chunk, dest):
    """Чанк → файл `dest` тулом модуля файлов → `None` (записано) или текст отказа тула."""
    answer = await call_tool(WRITE, (('path', dest), ('content', chunk.visible_name)), (chunk,),
                           trees=constraints(dest, chunk))
    words = ' '.join(item.text for item in answer if isinstance(item, TextChunk)).strip()
    return None if _echo(words, WRITE) else (words or texts.text('file_tool_failed', tool=WRITE, error='—'))
