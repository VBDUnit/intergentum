# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сценарий стенда глобальных дисков на двух настоящих процессах (фикстура теста, не образец кода модулей).

Родитель — головной процесс дерева: создаёт глобальный диск `/shared`, пишет в него `p.txt`, заводит процессную
комнату с корнем `stand_vdisk_child`. Ребёнок ждёт подключения к `/shared` (его модуль files спрашивает перечень у
головного, когда загрузились все модули), читает `p.txt`, пишет `c.txt` и просит головной создать глобальный `/made`.
Родитель дожидается `c.txt` и `/made` и печатает итог строкой в stdout: «vdisk: <c.txt> | made=<есть ли /made у
родителя>»."""
import asyncio

from kernel.acts import names as act_names
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from modules.stand_vdisk import state

DESCRIPTION = {'ru': 'тул стенда дисков', 'en': 'vdisk stand tool'}
QUANTUM = 0.05
#: Сколько ждать событий другого процесса, секунд.
DEADLINE = 60.0
FILES = 'files'


def _act(name):
    return state.CTX.kernel_get_act_atomic(act_names.async_twin(name))


async def _exists(path):
    return (await _act(act_names.FS_FILE_EXISTS_ACT_NAME).run_async(path)).value


async def _write(path, text):
    await _act(act_names.FS_FILE_WRITE_ACT_NAME).run_async(path, text.encode('utf-8'), True)


async def _read(path):
    return (await _act(act_names.FS_FILE_READ_ACT_NAME).run_async(path)).value.decode('utf-8')


async def _until(predicate):
    for _step in range(int(DEADLINE / QUANTUM)):
        if await predicate():
            return True
        await asyncio.sleep(QUANTUM)
    return False


async def _create_global(name):
    """Публичная функция модуля files по обязательной процедуре: загружен → функция есть, класс тот → вызов."""
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic(FILES):
        raise RuntimeError('the files module is not loaded')
    found = {item.name: item for item in ctx.kernel_get_module_public_functions_atomic(FILES)}
    if 'vdisk_create_pf_async' not in found:
        raise RuntimeError('files has no vdisk_create_pf_async')
    return await ctx.kernel_call_module_function_async(FILES, 'vdisk_create_pf_async', name, '2MB', 'global')


async def stand_vdisk_child():
    """Корень процессной комнаты ребёнка."""
    if not await _until(lambda: _exists('/shared/p.txt')):
        return 'ребёнок: /shared не подключился'
    seen = await _read('/shared/p.txt')
    await _write('/shared/c.txt', f'ребёнок прочёл: {seen}')
    await _create_global('/made')
    return 'ребёнок готов'


async def _scenario(root_id):
    from kernel.entities.activity import ToolLaunchParams
    ctx = state.CTX
    try:
        await _create_global('/shared')
        await _write('/shared/p.txt', 'от родителя')
        ctx.kernel_create_tool_room_atomic(root_id, ToolLaunchParams('stand_vdisk_child'), 'process')
        ready = await _until(lambda: _exists('/shared/c.txt'))
        made = await _until(lambda: _exists('/made'))
        text = await _read('/shared/c.txt') if ready else 'c.txt не появился'
        line = f'vdisk: {text} | made={made}'
    except Exception as error:                  # фикстура: исход сценария — строка для теста, не поломка
        line = f'vdisk: ошибка {type(error).__name__}: {error}'
    ctx.kernel_add_message_atomic(root_id, Message((TextChunk(line),), author=root_id))


def on_feed_added(payload):
    """«vdisk» со stdin в ленту корневой главной комнаты — сценарий задачей."""
    from kernel.activities import added_messages
    from kernel.entities.message import ServiceAuthor
    ctx = state.CTX
    room_id = ctx.kernel_get_main_room_atomic()
    if room_id is None or not ctx.kernel_activity_exists_atomic(room_id):
        return None
    root_id = ctx.kernel_get_activity_atomic(room_id).root_id
    for activity_id, message in added_messages(payload):
        if activity_id in (room_id, root_id) and message.author is ServiceAuthor.STDIN:
            texts = [chunk.text for chunk in message.chunks_non_atomic() if hasattr(chunk, 'text')]
            if texts and texts[0] == 'vdisk':
                ctx.kernel_spawn_task_non_atomic(_scenario, root_id, name='vdisk_scenario')
    return None


def register_tools(ctx):
    # Акты файлов, запросы и волны между мирами — внешнее взаимодействие «да» (двери проверяют скоуп актов тула).
    ctx.kernel_register_tool_atomic('stand_vdisk_child', stand_vdisk_child, DESCRIPTION, (), default_timeout=0,
                                    external=True)
