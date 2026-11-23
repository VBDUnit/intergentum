# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Цепочка селекторов провайдера (концепт инференса «Кастомный провайдер для агентной активности»; арх §3.1).

Регулировка агента «провайдер» (`agents/regulations.py`; канон v26.57) — селектор или список селекторов; строки с
`{{global.*}}` проходят рендер ядра.
Селектор — строка (имя провайдера) либо словарь: утверждение для имени провайдера и словарь утверждений по
параметрам модели (модель подходит, если хотя бы одно утверждение дало «да»); значение утверждения — имя, список
имён или дерево движка правил 042. Прогон по порядку: первый нашедший — выбран; дальше по цепочке — резерв для
ретрая (§3.5). Пусто — провайдер по умолчанию; регулировка «желаемая модель» — мягкое предпочтение модели. Пригоден
включённый провайдер, у облачного — с токеном, не остывающий после 429.

Селекция синхронная (её же зовут публичные функции класса «долгая»): деревья — синхронным входом проверки, асинхронные
узлы заменены на «нет» (честный фолбэк: не смогли проверить — модель не подходит); шаблон, требующий асинхронного
ответа, — селектор пропущен. Модели провайдера — явные имена его списка `models`, `default_model` и имена, найденные
опросом поставщика, под шаблоны списка.

Селекция не кешируется (вердикт 9 к отчёту 2.2): значение селектора может зависеть от глобальной переменной, смена
которой поколение меты агента не двигает. Кешируется только список моделей поставщика (`state.DISCOVERED`): задача
генерации опрашивает актом `inference.models.list` тех провайдеров, которых рассматривают селекторы-словари агента,
когда списка нет или истёк срок `[knowledge].models_ttl_sec`; селектор-словарь не нашёл модели — список его
провайдеров перезапрашивается раз за срок (промах не дёргает акт на каждой генерации). Поставщик не ответил —
неудача помнится `[knowledge].models_failure_ttl_sec`: в этот срок его не опрашивают и не предупреждают снова."""
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from modules.inference import state
from modules.inference.agents import regulations
from modules.inference.metrics import bank
from modules.inference.providers import knowledge
from modules.inference.providers import manager
from modules.inference.providers.families import base as families
from modules.inference.providers.families import catalogs
from sync.async_floor import AsyncManualResetEvent

#: Ключи селектора-словаря (вердикт 4 к отчёту 2.2).
SELECTOR_PROVIDER = 'provider'
SELECTOR_MODEL = 'model'
WILDCARDS = ('*', '?')
#: Рендер меты селектора: только `{{global.*}}`; вариативность `{a|b}` выключена — имя провайдера не случайно.
GLOBALS_ONLY = regulations.GLOBALS_ONLY
REASON_NONE = 'провайдер не выбран'
REASON_COOLING = 'провайдер остывает после 429'


def chain(ctx, regs):
    """`(кандидаты, причина)`: кандидаты — пары (провайдер, модель) по порядку цепочки, дубли убраны; пусто — причина."""
    found, raw = regs.try_get(regulations.PROVIDER)
    selectors = raw if isinstance(raw, list) else [raw] if found else []
    found, target = regs.try_get(regulations.TARGET_MODEL)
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
    considered, cooled = _considered(ctx, selector)
    for provider in considered:
        model = _pick_model(ctx, provider, selector.get(SELECTOR_MODEL), target)
        if model is not None:
            return (provider, model), cooled
    return None, cooled


def _considered(ctx, selector):
    """Провайдеры, которых рассматривает селектор-словарь: `(пригодные по порядку, остывал ли подошедший)`."""
    out = []
    cooled = False
    for name in state.PROVIDERS.names():
        provider = state.PROVIDERS.get(name)
        if not provider.usable or families.family_of(provider.family) is None \
                or not _matches(ctx, selector.get(SELECTOR_PROVIDER), provider.name):
            continue
        if _cooling(ctx, provider):
            cooled = True
            continue
        out.append(provider)
    return out, cooled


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
        card = _card(provider, name)
        if any(_matches(ctx, condition, card.get(parameter)) for parameter, condition in conditions.items()):
            return name
    return None


def live_facts(provider, model):
    """Сведения поставщика о модели из последнего опроса (`ModelFacts`) либо `None`."""
    found, listed = state.DISCOVERED.try_get(provider.name)
    return listed.facts.get(model) if found else None


def info_of(provider, model):
    """Слитая карточка модели провайдера (арх §4.1: оператор → живой опрос → карточки → умолчание); диалекта нет в
    сборке — `None`. Одна точка сборки карточки для селекции, публичных функций, GUI и генерации."""
    quirks = state.DIALECTS.get(provider.dialect)
    if quirks is None:
        return None
    return knowledge.model_info(state.SETTINGS, quirks, model, state.CARDS, live_facts(provider, model),
                                placement=provider.placement)


def _card(provider, name):
    info = info_of(provider, name)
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
        found, listed = state.DISCOVERED.try_get(provider.name)
        for name in listed.names if found else ():
            if name not in out and any(_matches(ctx, {'assert': 'str.matches_wildcard', 'pattern': pattern}, name)
                                       for pattern in patterns):
                out.append(name)
    return tuple(out)


def lists_to_refresh(ctx, regs, now):
    """Провайдеры, чей список моделей нужен агенту и устарел (списка нет или истёк срок): их рассматривают
    селекторы-словари агента либо у выбранного провайдера модель не задана («та, что загружена»)."""
    term = state.SETTINGS.knowledge.models_ttl_sec
    wanted = [provider for selector in _dict_selectors(ctx, regs) for provider in _considered(ctx, selector)[0]]
    wanted += _named(ctx, regs)
    out = []
    for provider in wanted:
        found, listed = state.DISCOVERED.try_get(provider.name)
        if _discoverable(provider) and (not found or now - listed.at >= term) and not _silent(provider, now) \
                and provider not in out:
            out.append(provider)
    return out


def lists_to_warm(now):
    """Провайдеры, чьи списки моделей спрашиваются при старте (решение владельца 03.11, трасса porridge): роль
    подбирает детализацию при рождении агента — до первой генерации, и без опроса окно ей было бы неизвестно."""
    term = state.SETTINGS.knowledge.models_ttl_sec
    out = []
    for provider in (state.PROVIDERS.get(name) for name in state.PROVIDERS.names()):
        if provider is None or not provider.usable or not _discoverable(provider) or _silent(provider, now):
            continue
        found, listed = state.DISCOVERED.try_get(provider.name)
        if not found or now - listed.at >= term:        # генерация успела спросить раньше — второй раз не спрашивать
            out.append(provider)
    return out


def _silent(provider, now):
    """Поставщик недавно не ответил на опрос — в срок памяти неудачи его не спрашивают."""
    found, failed_at = state.DISCOVERY_FAILED.try_get(provider.name)
    return found and now - failed_at < state.SETTINGS.knowledge.models_failure_ttl_sec


def _named(ctx, regs):
    """Провайдеры строк-селекторов и провайдер по умолчанию, которым нужен список: поставщик даёт сведения о моделях
    (живой слой карточки выбранной модели) либо модель не задана и мягкого предпочтения нет («та, что загружена»)."""
    found, target = regs.try_get(regulations.TARGET_MODEL)
    targeted = found and isinstance(target, str) and target
    found, raw = regs.try_get(regulations.PROVIDER)
    selectors = raw if isinstance(raw, list) else [raw] if found else []
    names = [item for item in (_rendered(ctx, selector) for selector in selectors) if isinstance(item, str)]
    if state.PROVIDERS.default:
        names.append(state.PROVIDERS.default)
    providers = (state.PROVIDERS.get(name) for name in names)
    return [provider for provider in providers if provider is not None and provider.usable
            and (gives_facts(provider) or not (targeted or provider.default_model))]


def lists_to_ask_again(ctx, regs, fresh, now):
    """Промах: селектор-словарь не нашёл модели — его провайдеры, чей список ещё не перезапрашивался по промаху в этот
    срок и не опрошен только что (`fresh` — имена опрошенных этой генерацией)."""
    out = []
    for selector in _dict_selectors(ctx, regs):
        considered = _considered(ctx, selector)[0]
        if any(_pick_model(ctx, provider, selector.get(SELECTOR_MODEL), None) is not None for provider in considered):
            continue
        for provider in considered:
            found, listed = state.DISCOVERED.try_get(provider.name)
            if _discoverable(provider) and provider.name not in fresh and not (found and listed.on_miss) \
                    and not _silent(provider, now) and provider not in out:
                out.append(provider)
    return out


def _dict_selectors(ctx, regs):
    found, raw = regs.try_get(regulations.PROVIDER)
    selectors = raw if isinstance(raw, list) else [raw] if found else []
    return [selector for selector in (_rendered(ctx, item) for item in selectors) if isinstance(selector, dict)]


def gives_facts(provider):
    """Поставщик даёт сведения о моделях: у диалекта объявлены источники списка (`models_sources`)."""
    quirks = state.DIALECTS.get(provider.dialect)
    return quirks is not None and bool(quirks.models_sources)


def _discoverable(provider):
    """Опрашивать есть смысл: в списке моделей есть шаблоны или поставщик даёт сведения о моделях."""
    return gives_facts(provider) or any(mark in model for model in provider.models for mark in WILDCARDS)


def forget(provider):
    """Сведения поставщика устарели (запрос отвергнут окончательно — например, переполнено окно): список
    переспрашивается перед следующей генерацией, не дожидаясь срока (ТЗ 2.2д §7 п.2)."""
    state.DISCOVERED.try_remove(provider.name)


async def discover(ctx, providers, now, *, on_miss=False, warm=False):
    """Опросить поставщиков актом `inference.models.list`; неответ — WARNING, прежний список. Возврат — имена
    опрошенных. Один опрос поставщика за раз (решение 03.11): опрос уже идёт (предзагрузка при старте и первая
    генерация совпали) — дождаться его, а не спрашивать второй раз. `warm` — предзагрузка при старте: неответ — INFO
    `inference.models_warm_failed` без памяти неудачи (генерация, которой список нужен, спросит и скажет сама)."""
    asked = set()
    for provider in providers:
        while True:
            done = AsyncManualResetEvent(f'inference.discovering.{provider.name}')
            if state.DISCOVERING.try_add(provider.name, done):
                try:
                    found, listed = state.DISCOVERED.try_get(provider.name)
                    if found and listed.at >= now:
                        asked.add(provider.name)     # спросили после нашего решения спросить — второй раз не нужно
                    elif await _ask(ctx, provider, now, on_miss, warm):
                        asked.add(provider.name)
                finally:
                    state.DISCOVERING.try_remove(provider.name)
                    done.set()
                break
            found, running = state.DISCOVERING.try_get(provider.name)
            if found:
                await running.wait(lambda: ctx.is_alive)
            if state.DISCOVERED.try_get(provider.name)[0]:
                asked.add(provider.name)
                break
            # Чужой опрос не удался (неудача предзагрузки памяти не ставит): нужен список — спросить самому, и неответ
            # скажется громко; предзагрузка за чужой неудачей не повторяет, память неудачи — тоже конец.
            if warm or _silent(provider, now):
                break
    if asked:
        _unmatched_overrides(ctx)
    return asked


async def _ask(ctx, provider, now, on_miss, warm):
    """Один опрос поставщика → удался ли."""
    act = ctx.kernel_get_act_atomic('inference.models.list')
    generation = state.SETTINGS.generation
    quirks = state.DIALECTS.get(provider.dialect)
    family = families.family_of(provider.family)
    options = {'extra': provider.extra, 'connect_timeout': generation.connect_timeout_sec,
               'wire': family.wire_options(quirks) if family is not None and quirks is not None else {},
               'read_timeout': generation.read_timeout_sec, 'transport': state.SETTINGS.transport.options(),
               'sources': list(quirks.models_sources) if quirks is not None else []}
    try:
        listed = (await act.run_async(provider.family, provider.dialect, provider.base_url, options,
                                      await manager.token_async(ctx, provider))).value
    except OSError as error:
        if warm:
            ctx.kernel_notify_atomic(SEVERITY_INFO, 'inference.models_warm_failed',
                                     f'провайдер «{provider.name}» не ответил на опрос моделей при старте: '
                                     f'{type(error).__name__} (спросит генерация, которой список нужен)')
            return False
        state.DISCOVERY_FAILED.set(provider.name, now)
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'inference.models_discovery_failed',
                                 f'провайдер «{provider.name}» не ответил на опрос моделей: {type(error).__name__} '
                                 f'(следующий опрос — не раньше чем через '
                                 f'{state.SETTINGS.knowledge.models_failure_ttl_sec:g} с)')
        return False
    state.DISCOVERY_FAILED.try_remove(provider.name)
    facts = tuple(catalogs.ModelFacts.of_value(item) for item in listed)
    state.DISCOVERED.set(provider.name, state.ModelList(tuple(item.name for item in facts), now, on_miss,
                                                        {item.name: item for item in facts}))
    return True


def _unmatched_overrides(ctx):
    """Запись оператора `[models.<имя>]`, не совпавшая ни с одной моделью опрошенных поставщиков, — WARNING раз на
    запись: сравнение по точному имени, и запись под чужим именем иначе молча не работает."""
    listed = {name: entry.names for name, entry in state.DISCOVERED.snapshot()}
    known = {model for names in listed.values() for model in names}
    for name in state.SETTINGS.models:
        if name in known or not state.OVERRIDES_WARNED.try_add(name, True):
            continue
        offered = ', '.join(model for names in listed.values() for model in names[:9])
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'inference.model_override_unmatched',
                                 f'запись [models.{name}] не подошла ни к одной модели опрошенных поставщиков '
                                 f'({", ".join(listed)}); имена у поставщиков: {offered or "—"}')


def _model(provider, target):
    """Мягкое предпочтение, иначе модель провайдера; не задана — первая из опроса поставщика (у LM Studio — загруженная,
    `inference.models.list` ставит её первой); опроса нет — пусто (сервер возьмёт свою)."""
    if target or provider.default_model:
        return target or provider.default_model
    found, listed = state.DISCOVERED.try_get(provider.name)
    return listed.names[0] if found and listed.names else ''



def _cooling(ctx, provider):
    return bank.is_cooling(ctx, provider.name)
