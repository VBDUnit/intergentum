# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Цепочка селекторов провайдера (концепт инференса «Кастомный провайдер для агентной активности»; арх §3.1).

Мета агента `inference.provider` — селектор или список селекторов; строки с `{{global.*}}` проходят рендер ядра.
Селектор — строка (имя провайдера) либо словарь: утверждение для имени провайдера и словарь утверждений по
параметрам модели (модель подходит, если хотя бы одно утверждение дало «да»); значение утверждения — имя, список
имён или дерево движка правил 042. Прогон по порядку: первый нашедший — выбран; дальше по цепочке — резерв для
ретрая (§3.5). Пусто — провайдер по умолчанию; `inference.target_model` — мягкое предпочтение модели. Пригоден
включённый провайдер, у облачного — с токеном, не остывающий после 429.

Селекция синхронная (её же зовут публичные функции класса «долгая»): деревья — синхронным входом проверки, асинхронные
узлы заменены на «нет» (честный фолбэк: не смогли проверить — модель не подходит); шаблон, требующий асинхронного
ответа, — селектор пропущен. Модели провайдера — явные имена его списка `models`, `default_model` и имена, найденные
опросом поставщика (`state.DISCOVERED`, пополняет задача генерации актом `inference.models.list`), под шаблоны списка."""
from kernel.entities.meta import AREA_GLOBAL
from kernel.notifications import SEVERITY_WARNING
from kernel.render import TextRenderOptions
from modules.inference import state
from modules.inference.metrics import bank
from modules.inference.providers import knowledge
from modules.inference.providers.families import base as families

PROVIDER_KEY = 'inference.provider'
TARGET_MODEL_KEY = 'inference.target_model'
#: Ключи селектора-словаря.
# CANON-QUESTION: концепт инференса называет части селектора-JSON («утверждение для имени провайдера» и «словарь
# утверждений для выбора модели»), но не их ключи; здесь — `provider` и `model`. Вопрос — в отчёте захода 2.2.
SELECTOR_PROVIDER = 'provider'
SELECTOR_MODEL = 'model'
WILDCARDS = ('*', '?')
#: Рендер меты селектора: только `{{global.*}}`; вариативность `{a|b}` выключена — имя провайдера не случайно.
GLOBALS_ONLY = TextRenderOptions(substitute_variants=False, substitute_globals=True)
REASON_NONE = 'провайдер не выбран'
REASON_COOLING = 'провайдер остывает после 429'


def chain(ctx, activity):
    """`(кандидаты, причина)`: кандидаты — пары (провайдер, модель) по порядку цепочки, дубли убраны; пусто — причина."""
    found, raw = activity.meta.try_get(AREA_GLOBAL, PROVIDER_KEY)
    selectors = raw if isinstance(raw, list) else [raw] if found else []
    found, target = activity.meta.try_get(AREA_GLOBAL, TARGET_MODEL_KEY)
    target = target if found and isinstance(target, str) and target else None
    out = []
    cooling = False
    for selector in selectors:
        picked, cooled = _apply(ctx, selector, target)
        cooling = cooling or cooled
        if picked is not None and picked not in out:
            out.append(picked)
    default = state.PROVIDERS.get(state.PROVIDERS.default) if state.PROVIDERS.default else None
    if default is not None:
        if _cooling(ctx, default):
            cooling = True
        elif default.usable:
            picked = (default, _model(default, target))
            if picked not in out:
                out.append(picked)
    if out:
        return tuple(out), None
    return (), REASON_COOLING if cooling else REASON_NONE


def _apply(ctx, selector, target):
    """Один селектор → `((провайдер, модель) | None, остывал ли подошедший)`."""
    selector = _rendered(ctx, selector)
    if isinstance(selector, str):
        provider = state.PROVIDERS.get(selector)
        if provider is None or not provider.usable:
            return None, False
        if _cooling(ctx, provider):
            return None, True
        return (provider, _model(provider, target)), False
    if not isinstance(selector, dict):
        return None, False
    cooled = False
    for name in state.PROVIDERS.names():
        provider = state.PROVIDERS.get(name)
        if not provider.usable or families.serializer(provider.family) is None \
                or not _matches(ctx, selector.get(SELECTOR_PROVIDER), provider.name):
            continue
        if _cooling(ctx, provider):
            cooled = True
            continue
        model = _pick_model(ctx, provider, selector.get(SELECTOR_MODEL), target)
        if model is not None:
            return (provider, model), cooled
    return None, cooled


def _rendered(ctx, value):
    """Строки с подстановками — рендером ядра; ответ требует асинхронного утверждения — селектор не годен."""
    if isinstance(value, str):
        if '{{' not in value:
            return value
        return ctx.kernel_try_render_text_non_atomic(value, None, GLOBALS_ONLY)
    if isinstance(value, dict):
        return {key: _rendered(ctx, item) for key, item in value.items()}
    if isinstance(value, list):
        return [_rendered(ctx, item) for item in value]
    return value


def _matches(ctx, condition, value):
    """Утверждение селектора над значением: нет условия — «да»; строка — равенство (имена без регистра), список —
    вхождение, словарь — дерево движка правил."""
    if condition is None:
        return True
    if isinstance(condition, str):
        return isinstance(value, str) and condition.casefold() == value.casefold()
    if isinstance(condition, list):
        return any(_matches(ctx, item, value) for item in condition if isinstance(item, str))
    if isinstance(condition, dict):
        tree = ctx.kernel_parse_assertion_tree_non_atomic(condition, 'structure')
        if ctx.kernel_assertion_tree_has_async_nodes_atomic(tree):
            tree = ctx.kernel_assertion_tree_replace_async_nodes_non_atomic(tree, False)
        return tree.check(value) is True
    return False


def _pick_model(ctx, provider, conditions, target):
    """Первая модель провайдера, у которой хотя бы одно утверждение словаря дало «да» (мягкое предпочтение — первой)."""
    names = models_of(ctx, provider)
    if target in names:
        names = (target,) + tuple(name for name in names if name != target)
    if conditions is None:
        return names[0] if names else _model(provider, target)
    if not isinstance(conditions, dict):
        return None
    for name in names:
        quirks = state.DIALECTS.get(provider.dialect)
        card = _card(name, quirks)
        if any(_matches(ctx, condition, card.get(parameter)) for parameter, condition in conditions.items()):
            return name
    return None


def _card(name, quirks):
    info = knowledge.model_info(state.SETTINGS, quirks, name) if quirks is not None else None
    card = {'name': name}
    if info is not None:
        card.update(context_window=info.context_window, max_output=info.max_output,
                    tools_placement=info.tools_placement, continuation_style=info.continuation_style)
    return card


def models_of(ctx, provider):
    """Имена моделей провайдера: явные из списка, модель по умолчанию, найденные опросом — под шаблоны списка."""
    explicit = [name for name in provider.models if not any(mark in name for mark in WILDCARDS)]
    patterns = [name for name in provider.models if any(mark in name for mark in WILDCARDS)]
    out = list(explicit)
    if provider.default_model and provider.default_model not in out:
        out.append(provider.default_model)
    if patterns:
        found, discovered = state.DISCOVERED.try_get(provider.name)
        for name in discovered if found else ():
            if name not in out and any(_matches(ctx, {'assert': 'str.matches_wildcard', 'pattern': pattern}, name)
                                       for pattern in patterns):
                out.append(name)
    return tuple(out)


def wants_discovery(activity):
    """Есть ли в мете агента селектор-словарь — ему нужны имена моделей поставщика."""
    found, raw = activity.meta.try_get(AREA_GLOBAL, PROVIDER_KEY)
    selectors = raw if isinstance(raw, list) else [raw] if found else []
    return any(isinstance(selector, dict) for selector in selectors)


async def discover(ctx):
    """Опросить поставщиков с шаблонами в списке моделей (`inference.models.list`); неответ — WARNING, прежний список."""
    act = ctx.kernel_get_act_atomic('inference.models.list')
    for name in state.PROVIDERS.names():
        provider = state.PROVIDERS.get(name)
        if not provider.usable or families.serializer(provider.family) is None \
                or not any(mark in model for model in provider.models for mark in WILDCARDS):
            continue                                     # семейство не поддержано сборкой — опрашивать нечем
        try:
            names = (await act.run_async(provider.family, provider.dialect, provider.base_url, provider.token)).value
        except OSError as error:
            ctx.kernel_notify_atomic(SEVERITY_WARNING, 'inference.models_discovery_failed',
                                     f'провайдер «{provider.name}» не ответил на опрос моделей: {type(error).__name__}')
            continue
        state.DISCOVERED.set(provider.name, tuple(str(item) for item in names))


def _model(provider, target):
    return target or provider.default_model


def _cooling(ctx, provider):
    return bank.is_cooling(ctx, provider.name)
