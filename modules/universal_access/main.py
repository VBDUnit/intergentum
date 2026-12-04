# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль универсального доступа к информации — `universal_access` (арх `architecture_module_universal_access.md`;
ТЗ `TZ_modules_web_access` §3).

Оркестратор доступа: пара тулов `open`/`fetch` на одном ядре принимает пачку источников, раздаёт добычу тулам
поставщиков (скачивание, файлы, поиск) печатью вызовов в свою ленту, добытые байты отдаёт извлекателям-эффекторам
модулей контента и собирает один ответ. Некритический, жёстких зависимостей нет: поставщики и форматы деградируют
раздельно. Публичная функция готовит просмотр веб-страницы. Своих актов и подписок нет (арх §10, §12, §16). Эффекторы (арх §9; ТЗ починки
`fetch` 06.11): распознавание веб-страницы по байтам и её цена в контексте, извлекатель веб-страниц на своей либе
`html_to_md`, извлекатель лент RSS / Atom; утверждение `html.is_content` (арх §11).

`init` (арх §4): состояние → настройки → утверждения → эффекторы → тулы → бекенд просмотрщика."""
from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC
from modules.universal_access import schema, state
from modules.universal_access.public.viewer import FUNCTION, LIMITS_FUNCTION, html_preview_limits, render_html_view


def _assertions(ctx):
    from modules.universal_access.assertions import html
    names = []
    for descriptor in html.assertions():
        ctx.kernel_register_assertion_atomic(**descriptor)
        names.append(descriptor['name'])
    state.ASSERTIONS = tuple(names)


def _effectors(ctx):
    """Порядок канона контент-модулей: распознавание и токены → извлекатели (HTML, ленты)."""
    from modules.universal_access.effectors import feeds, html, preview, recognize
    settings = state.SETTINGS
    normalize = ctx.kernel_normalize_type_hint_atomic
    names = []
    for effector in (*recognize.effectors(normalize, settings.tokens.stub_tokens),
                     *html.effectors(normalize, settings.multimodal.max_images),
                     *feeds.effectors(normalize, settings.feeds.max_entries, settings.feeds.max_description_chars),
                     *preview.effectors(normalize, settings.tokens.stub_tokens)):
        ctx.kernel_register_effector_atomic(effector)
        names.append(effector.name)
    state.EFFECTORS = tuple(names)


def _tools(ctx):
    from modules.universal_access import tools
    names = []
    for descriptor, body in tools.all_tools(state.SETTINGS):
        ctx.kernel_register_tool_atomic(body=body, **descriptor)
        names.append(descriptor['name'])
    state.TOOLS = tuple(names)


def init(ctx):
    state.reset()
    state.CTX = ctx
    state.SETTINGS = schema.check(ctx.kernel_get_module_settings_atomic(schema.AccessSettings))
    _assertions(ctx)
    _effectors(ctx)
    _tools(ctx)
    ctx.kernel_register_public_function_atomic(FUNCTION, render_html_view,
                                               'Подготовить сохранённую веб-страницу к показу.', FUNCTION_ASYNC)
    ctx.kernel_register_public_function_atomic(LIMITS_FUNCTION, html_preview_limits,
                                               'Два бюджета показа HTML: обычный и по кнопке.', FUNCTION_ATOMIC)
    return None


def unload(ctx):
    """Снятие тулов, эффекторов и утверждений в обратном порядке регистрации (живые исполнения ядро уже остановило),
    сброс состояния."""
    from kernel.tools import ToolInUseError
    ctx.kernel_unregister_public_function_atomic(LIMITS_FUNCTION)
    ctx.kernel_unregister_public_function_atomic(FUNCTION)
    for name in reversed(state.TOOLS):
        try:
            ctx.kernel_delete_tool_atomic(name)
        except ToolInUseError:
            pass        # живое исполнение держит имя до своего конца — остаток снимет ядро по журналу
    for name in reversed(state.EFFECTORS):
        ctx.kernel_delete_effector_atomic(name)
    for name in reversed(state.ASSERTIONS):
        ctx.kernel_delete_assertion_atomic(name)
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None         # оркестрация живёт в телах исполнений, своего состояния нет


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None         # всё для повтора — аргументы вызова в записи активности


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    from modules.universal_access import snapshot
    return snapshot.restart_body(tool_activity)
