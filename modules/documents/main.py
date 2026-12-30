# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль документов — `documents` (арх `architecture_module_documents.md`; решения владельца 27.10, план захода).

Вносит тип «документ» (pdf, docx, pptx, xlsx) и всё, что в документы кладут: чтение, таблицы, поиск, создание (в т. ч.
pdf по ГОСТ), правка на месте, рисование страниц, графики, формулы, QR и штрихкоды, чтение QR с фото. Библиотеки —
свои копии в `lib/`; работают в процессах-воркерах пула (эффекторы `pool_only`), в процессе системы — только
распознавание по шапке и генерация кодов. Двери к либам — `.facades/` (фасады фасадописателя) и
`.safe_shell/`.

`init`: состояние → настройки → утверждения → эффекторы (распознавание и токены → содержимое → создание и правка →
страницы и фото) → публичные функции → тулы. Подписок нет (решение владельца 27.10: на паузе модулю делать нечего).
Состояния модуля в кадре снимка нет; тулы чтения и рисования восстанавливаются рестартом, создания и правки — обрывом."""
from modules.documents import schema, state


def _assertions(ctx):
    from modules.documents.assertions import document
    names = []
    for descriptor in document.assertions():
        ctx.kernel_register_assertion_atomic(**descriptor)
        names.append(descriptor['name'])
    state.ASSERTIONS = tuple(names)


def _effectors(ctx):
    from modules.documents.effectors import content, make, pages, recognize
    normalize = ctx.kernel_normalize_type_hint_atomic
    names = []
    for effector in (recognize.effectors(state.SETTINGS, normalize) + content.effectors(state.SETTINGS, normalize)
                     + make.effectors(state.SETTINGS) + pages.effectors(state.SETTINGS)):
        ctx.kernel_register_effector_atomic(effector)
        names.append(effector.name)
    state.EFFECTORS = tuple(names)


def _public_functions(ctx):
    from kernel.modules.model import FUNCTION_ASYNC
    from modules.documents.public import viewer
    for name, function, description in viewer.FUNCTIONS:
        ctx.kernel_register_public_function_atomic(name, function, description, FUNCTION_ASYNC)
    state.PUBLIC_FUNCTIONS = tuple(name for name, _, _ in viewer.FUNCTIONS)


def _tools(ctx):
    from modules.documents import snapshot
    names = []
    for group in snapshot.GROUPS:
        for descriptor, body in group.tools(state.SETTINGS):
            ctx.kernel_register_tool_non_atomic(body=body, **descriptor)
            names.append(descriptor['name'])
    state.TOOLS = tuple(names)


def init(ctx):
    state.reset()
    state.CTX = ctx
    state.SETTINGS = ctx.kernel_get_module_settings_atomic(schema.DocumentsSettings)
    _assertions(ctx)
    _effectors(ctx)
    _public_functions(ctx)
    _tools(ctx)
    return None


def unload(ctx):
    """Снятие в обратном порядке регистраций: тулы (живые исполнения ядро уже остановило) → публичные функции →
    эффекторы → утверждения."""
    from kernel.tools import ToolInUseError
    for name in reversed(state.TOOLS):
        try:
            ctx.kernel_delete_tool_atomic(name)
        except ToolInUseError:
            pass        # живое исполнение держит имя до своего конца — остаток снимет ядро по журналу
    for name in reversed(state.PUBLIC_FUNCTIONS):
        ctx.kernel_unregister_public_function_atomic(name)
    for name in reversed(state.EFFECTORS):
        ctx.kernel_delete_effector_atomic(name)
    for name in reversed(state.ASSERTIONS):
        ctx.kernel_delete_assertion_atomic(name)
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None         # всё для повтора — в ленте: аргументы вызова


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None         # посреди работы состояние не меняется


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    from modules.documents import snapshot
    return snapshot.restore_body(tool_activity)
