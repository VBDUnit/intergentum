# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Учебное приложение к руководству docs_ru/guides/library-api.md."""
import asyncio
from pathlib import Path
import shutil
import sys
import tempfile
import tomllib

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from kernel.activities import KEEP_META
from kernel.acts.names import FS_FILE_INFO_ACT_NAME, async_twin
from kernel.entities.activity import AgentActivityParams, ToolLaunchParams
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.events import FORM_ASYNC_TASK
from kernel.kernel import Kernel
from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC
from kernel.settings import KernelSettings
from kernel.tools.model import TOOL_FINISHED


def prepare_modules(directory):
    names = ("bootstrap", "roles", "recognizer", "typhon_light", "forwarding")
    table = tomllib.loads((ROOT / "modules_table.toml").read_text("utf-8"))
    for name in names:
        shutil.copytree(ROOT / "modules" / name, directory / name,
                        ignore=shutil.ignore_patterns("__pycache__"))
    return {name: table[name] for name in names}


async def edit_report(kernel, agent, author):
    activities = kernel.activities
    title = TextChunk("Отчёт")
    data = bytes(range(256)) * 4096
    attachment = activities.kernel_create_binary_chunk_from_bytes_atomic(data, extension="bin")
    cooling = await attachment.request_cool_async()
    offset = attachment.size - 1
    last_byte = attachment.try_read(offset, 1)
    if last_byte is None:
        last_byte = await attachment.read_async(offset, 1)
    print("Температура:", attachment.temperature, "·", cooling.reason, "· байт:", last_byte[0])

    attachment.meta.set(AREA_GLOBAL, "example.part", "samples")
    message_id = activities.kernel_add_message_atomic(agent, Message((title, attachment), author=author))
    message = activities.kernel_get_message_atomic(agent, message_id)
    message.meta.set(AREA_GLOBAL, "example.stage", "draft")
    feed = activities.kernel_get_feed_snapshot_non_atomic(agent)
    saved = next(item for item in feed.messages if item.id == message_id)
    replacement = Message((TextChunk("Готово"), attachment))
    edit = activities.kernel_cas_replace_message_content_atomic(
        saved.generation, agent, message_id, replacement, KEEP_META)
    if not edit.applied:
        raise RuntimeError("Сообщение изменилось после чтения")
    updated = activities.kernel_get_message_atomic(agent, message_id)
    print("Текст после правки:", updated.chunks_non_atomic()[0].text)
    activities.kernel_remove_message_atomic(agent, message_id)

    tree = kernel.rules.kernel_parse_assertion_tree_non_atomic(
        {"assert": "str.length_in_range", "min": 1, "max": 20}, "structure", strict=True)
    verdict = await kernel.rules.kernel_check_assertion_tree_async(tree, title.text)
    length = kernel.multimodal.kernel_get_effector_atomic("analyzer_text_length")
    measurement = await length.invoke_async(title)
    print("Название прошло проверку:", verdict is True, "· знаков:", measurement["value"])

    stat = kernel.acts.kernel_get_act_atomic(async_twin(FS_FILE_INFO_ACT_NAME))
    info = (await stat.run_async(str(ROOT / "kernel_table.toml"))).value
    print("Размер таблицы ядра в байтах:", info.size)


def require_function(modules, owner, name, kind):
    if modules.kernel_module_exists_atomic(owner):
        for info in modules.kernel_get_module_public_functions_atomic(owner):
            if info.name == name and info.function_class == kind:
                return
    raise RuntimeError(f"Требуется {owner}.{name} класса {kind}")


def answer_from(activities, agent, tool_id):
    feed = activities.kernel_get_feed_snapshot_non_atomic(agent)
    return next(message.chunks[0].text for message in reversed(feed.messages)
                if message.author == tool_id and message.chunks)


async def calculate(kernel, room, agent):
    modules = kernel.modules
    activities = kernel.activities
    require_function(modules, "roles", "roles_set", FUNCTION_ASYNC)
    require_function(modules, "recognizer", "recognizer_is_tool_allowed", FUNCTION_ATOMIC)
    require_function(modules, "recognizer", "recognizer_check_tool_call_async", FUNCTION_ASYNC)
    role, _ = await modules.kernel_call_module_function_async("roles", "roles_set", agent, "worker")
    right = modules.kernel_call_module_function_atomic(
        "recognizer", "recognizer_is_tool_allowed", agent, "calculate")
    print("Роль:", role, "· право на calculate:", right["allowed"])

    for expression in ("", "6 * 7"):
        args = {"expression": expression}
        probe = await modules.kernel_call_module_function_async(
            "recognizer", "recognizer_check_tool_call_async", agent, "calculate", args)
        print(f"Проверка {expression!r}: {probe['reason']}")
        if not probe["checked"] or not probe["allowed"]:
            continue
        # Заранее заданная операция самого приложения.
        tool = activities.kernel_create_tool_activity_atomic(
            agent, ToolLaunchParams("calculate", tuple(args.items())))
        await activities.kernel_wait_activity_gone_async(tool)
        print("Ответ на вызов приложения:", answer_from(activities, agent, tool))

    # В этой комнате один агент и один ожидаемый вызов. Подписываемся до публикации.
    finished = asyncio.get_running_loop().create_future()

    async def on_finished(event):
        if event.room_id == room and event.tool_name == "calculate" and not finished.done():
            finished.set_result(event.activity_id)

    subscription = kernel.events.kernel_subscribe_atomic(TOOL_FINISHED, on_finished, FORM_ASYNC_TASK)
    try:
        call = TextChunk('calculate(expression="9 * 7")')
        activities.kernel_add_message_atomic(agent, Message((call,), author=agent))
        tool = await asyncio.wait_for(finished, timeout=30)
        await activities.kernel_wait_activity_gone_async(tool)
        print("Ответ на вызов из ленты:", answer_from(activities, agent, tool))
    finally:
        kernel.events.kernel_unsubscribe_atomic(subscription)


async def main():
    with tempfile.TemporaryDirectory() as work:
        directory = Path(work) / "modules"
        table = prepare_modules(directory)
        swap = Path(work) / "swap"
        swap.mkdir()
        hashes = tomllib.loads((ROOT / "kernel_table.toml").read_text("utf-8"))
        kernel = Kernel(KernelSettings(block_swap_dir=str(swap)), kernel_table=hashes)
        try:
            modules = kernel.modules
            report = modules.kernel_load_modules_non_atomic(str(directory), table)
            if set(report.loaded) != set(table):
                raise RuntimeError(f"Загружены {report.loaded}. Ошибки: {report.failed}")
            kernel.kernel_attach_event_loop_non_atomic()
            require_function(modules, "bootstrap", "start_root_room", FUNCTION_ASYNC)
            room = await modules.kernel_call_module_function_async(
                "bootstrap", "start_root_room", {"kind": "agent"})
            activities = kernel.activities
            root = activities.kernel_get_activity_info_atomic(room).root_activity_id
            agent = activities.kernel_create_agent_activity_atomic(room, AgentActivityParams())
            await edit_report(kernel, agent, root)
            await calculate(kernel, room, agent)
            activities.kernel_delete_activity_atomic(agent)
            activities.kernel_delete_room_long_atomic(room)
        finally:
            exit_code = await kernel.kernel_shutdown_async()
    return exit_code


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
