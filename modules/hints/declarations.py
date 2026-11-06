# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Декларации и напоминания (арх §4, §16; ТЗ фазы 3 §2, §4): сбор по родословной, счёт периода, готовые варианты
формулировок, вставка напоминания.

Всё здесь, кроме подготовки вариантов, зовётся под замком ядра (синхронный обработчик повода): только атомарные двери,
без рендера (рендер вариантов под замком запрещён — канон 040) и без ожиданий. Варианты готовит задача модуля вне
замка; на поводе берётся готовая строка случайностью ядра.

Служебная вставка (декларация, напоминание) делается внутри скоупа `inference.disable` у меты агента — готовая
механика (реестр 120, навык modules ямы §0д): гейт инференса на вставку генерацию не ставит, а другие модули, которые
реагируют на поводы, видят «агент в скоупе» и вставку поводом не считают. На сообщении — `no_forward`: пересылка его
результатом умершего агента не унесёт."""
import dataclasses

from kernel.entities.activity import AgentActivity
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.entities.predicates import COND_EQUALS, MessagePredicate, SearchOptions
from kernel.notifications import SEVERITY_WARNING
from kernel.render import VARIANTS_ONLY
from modules.hints import prose, state

DECLARATION_KEY = 'hint.declaration'
BY_KEY = 'hint.by'
HINT_KEY = 'hint'
OF_KEY = 'hint.of'
CLOCK_KEY = 'hint.clock'
COMPRESS_DISABLE_KEY = 'compress.disable'
NO_FORWARD_KEY = 'no_forward'
INFERENCE_DISABLE_KEY = 'inference.disable'
STOCK_PREFIX = 'stock:'
#: Варианты `{а|б}` и `{{global.*}}`, без условных блоков (арх §9 формата: рендер обязан быть мгновенным).
RENDER_OPTIONS = dataclasses.replace(VARIANTS_ONLY, substitute_globals=True)
DECLARATIONS = MessagePredicate(meta_key=DECLARATION_KEY, meta_condition=COND_EQUALS, meta_value=True)
ALONG_LINEAGE = SearchOptions(backwards=True)
OWN_FEED = SearchOptions(stop_at_start=True, backwards=True)


@dataclasses.dataclass(frozen=True)
class Found:
    """Декларация, действующая на агента: сообщение, где лежит (своя лента или предка), разобранная структура."""
    message: object
    activity_id: object
    parsed: object
    own: bool

    @property
    def key(self):
        """Чьи напоминания (`hint.of`): id сообщения-декларации."""
        return self.message.id.value

    @property
    def origin(self):
        """С какого времени считаются минуты, пока напоминаний нет: время декларации."""
        return self.message.time


@dataclasses.dataclass(frozen=True)
class Stock:
    """Стоковое напоминание из настроек модуля (решение владельца 06.11): на каждого агента, как своя декларация без
    сообщения; минуты — от рождения агента; варианты — общий кеш часов (`state.STOCK`)."""
    name: str
    parsed: object
    origin: object
    own: bool = True

    @property
    def key(self):
        return STOCK_PREFIX + self.name


def meta_value(message, key):
    found, value = message.meta.find_visible(key)
    return value if found else None


def is_service(message):
    """Служебное сообщение (декларация, напоминание любого модуля) — помечено `no_forward`."""
    return meta_value(message, NO_FORWARD_KEY) is True


def declaration_message(text, by=None):
    """Сообщение-декларация: проза + метки (арх §15)."""
    message = Message((TextChunk(text),))
    message.meta.set(AREA_GLOBAL, DECLARATION_KEY, True)
    message.meta.set(AREA_GLOBAL, COMPRESS_DISABLE_KEY, 1)
    message.meta.set(AREA_GLOBAL, NO_FORWARD_KEY, True)
    if by is not None:
        message.meta.set(AREA_GLOBAL, BY_KEY, by.value)
    return message


def reminder_message(text, key):
    """Сообщение-напоминание (автор — никто: для модели это не её слова; решение владельца 02.11); `key` — чьё:
    id декларации либо `stock:<имя>`."""
    message = Message((TextChunk(text),))
    message.meta.set(AREA_GLOBAL, HINT_KEY, True)
    message.meta.set(AREA_GLOBAL, OF_KEY, key)
    message.meta.set(AREA_GLOBAL, NO_FORWARD_KEY, True)
    return message


def clock_message(text):
    """Печать при создании агента: автор — никто, служебная (`no_forward`), не напоминание декларации."""
    message = Message((TextChunk(text),))
    message.meta.set(AREA_GLOBAL, CLOCK_KEY, True)
    message.meta.set(AREA_GLOBAL, NO_FORWARD_KEY, True)
    return message


def text_of(message):
    return ''.join(chunk.text for chunk in message.chunks_non_atomic() if isinstance(chunk, TextChunk))


def service_scope(activity):
    """Скоуп «служебная вставка» на агенте (см. докстринг модуля)."""
    return activity.meta.scope(AREA_GLOBAL, INFERENCE_DISABLE_KEY)


def collect(ctx, agent_id):
    """Декларации, действующие на агента: своя лента — все; ленты предков в пределах комнаты — только области
    «и субагентам» и «все внутри» (арх §16). Не разобралась — оповещение, пропуск (не удаляется)."""
    out = []
    for activity_id, message in ctx.kernel_collect_messages_ascending_atomic(agent_id, DECLARATIONS, ALONG_LINEAGE):
        parsed = prose.parse(text_of(message))
        if parsed is None:
            ctx.kernel_notify_atomic(SEVERITY_WARNING, 'hints.declaration_invalid',
                                     f'declaration {message.id.value} is not parsed: markers damaged, skipped')
            continue
        own = activity_id == agent_id
        if not own and parsed.scope == prose.SCOPE_ME:
            continue
        out.append(Found(message, activity_id, parsed, own))
    return out


def stock(ctx, activity):
    """Стоковые напоминания, действующие на агента: все из настроек, у которых готовы варианты (кеш часов)."""
    out = []
    for name, reminder in state.SETTINGS.stock.items():
        every = prose.parse_every(reminder.every)
        if every is None:
            continue                                              # кривой период — оповещает `clock.refresh`
        parsed = prose.Declaration(prose.SCOPE_ME, every[0], every[1], reminder.times or None, reminder.text)
        out.append(Stock(name, parsed, activity.created))
    return out


def reminders_of(ctx, agent_id, key):
    """Напоминания декларации (по `key`) в ленте агента (с конца)."""
    return ctx.kernel_find_messages_atomic(agent_id, OF_KEY, key)


def _text_tokens(ctx, message):
    """Токены текстовых чанков сообщения (оценка по символам — арифметика); бинарные не в счёт — консервативно:
    двери «токены из кеша» у модулей нет, считать бинарь под замком канон не велит (решение владельца 02.11)."""
    total = 0
    for chunk in message.chunks_non_atomic():
        if isinstance(chunk, TextChunk):
            value = ctx.kernel_get_chunk_tokens_non_atomic(chunk)
            total += value if value > 0 else 0
    return total


def due(ctx, agent_id, found, occasion):
    """Взведённые декларации из `found` на поводе `occasion` (сообщение в ленте агента). Один проход ленты с конца до
    опоры каждой декларации — её последнего напоминания, а если его нет, самой декларации в своей ленте; у
    унаследованной без напоминаний опоры нет — до начала ленты (или до глубины просмотра: дальше — период прошёл)."""
    pending = {}
    for item in found:
        times = item.parsed.times
        if times and len(reminders_of(ctx, agent_id, item.key)) >= times:
            continue                                              # исчерпана
        pending[item.key] = {'item': item, 'count': 0, 'anchor': None}
    if not pending:
        return []
    length = ctx.kernel_get_feed_length_atomic(agent_id)
    limit = state.SETTINGS.limits.scan_limit
    open_ids = set(pending)
    index = length - 1
    while open_ids and index >= 0 and length - index <= limit:
        message = ctx.kernel_get_message_at_atomic(agent_id, index)
        of = meta_value(message, OF_KEY)
        for key in tuple(open_ids):
            entry = pending[key]
            if of == key or message.id.value == key:
                entry['anchor'] = message
                open_ids.discard(key)
                continue
            kind = entry['item'].parsed.every_kind
            if kind == prose.EVERY_MESSAGES and message.author == agent_id:
                entry['count'] += 1
            elif kind == prose.EVERY_KTOKENS and not is_service(message):
                entry['count'] += _text_tokens(ctx, message)
        index -= 1
    out = []
    for entry in pending.values():
        parsed = entry['item'].parsed
        anchor = entry['anchor']
        if parsed.every_kind == prose.EVERY_MINUTES:
            since = anchor.time if anchor is not None else entry['item'].origin
            ready = since is not None and (occasion.time - since).total_seconds() >= parsed.every * 60
        elif parsed.every_kind == prose.EVERY_KTOKENS:
            ready = anchor is None and not entry['item'].own or entry['count'] >= parsed.every * 1000
        else:
            ready = anchor is None and not entry['item'].own or entry['count'] >= parsed.every
        if ready:
            out.append(entry['item'])
    return out


# --- варианты формулировок ---


def _key(item):
    return item.message.id.value, item.parsed.text


def ready_variant(ctx, item):
    """Готовая строка напоминания (случайностью ядра) либо `None` — вариантов ещё нет: поставлена подготовка (у
    стоковых — ждём такта часов)."""
    if isinstance(item, Stock):
        found, variants = state.STOCK.try_get(item.name)
        return variants[ctx.kernel_random_below_atomic(len(variants))] if found and variants else None
    found, variants = state.VARIANTS.try_get(_key(item))
    if found and variants:
        return variants[ctx.kernel_random_below_atomic(len(variants))]
    if state.PENDING.try_add(_key(item), True):
        ctx.kernel_spawn_task_non_atomic(prepare_async, ctx, item.message.id.value, item.parsed.text,
                                         name=f'hints.prepare {item.message.id.value}')
    return None


def render_variants(ctx, text):
    """Варианты формулировки: рендер вне замка (`{а|б}`, `{{global.*}}`); не вышло — пусто + оповещение."""
    count = max(1, state.SETTINGS.limits.variants_per_declaration)
    limit = state.SETTINGS.limits.max_hint_chars
    out = []
    for _ in range(count):
        rendered = ctx.kernel_try_render_text_non_atomic(text, None, RENDER_OPTIONS)
        if rendered is None:
            ctx.kernel_notify_atomic(SEVERITY_WARNING, 'hints.render_failed',
                                     'reminder variants are not rendered: the occasions are skipped until it works')
            return ()
        if len(rendered) > limit:
            ctx.kernel_notify_atomic(SEVERITY_WARNING, 'hints.reminder_cut', f'a reminder is longer than {limit} '
                                     f'characters and is cut')
            rendered = rendered[:limit]
        out.append(rendered)
    return tuple(dict.fromkeys(out))


def remember(declaration_id, text, variants):
    key = (declaration_id, text)
    if variants:
        state.VARIANTS.set(key, variants)
    state.PENDING.try_remove(key)


async def prepare_async(ctx, declaration_id, text):
    """Отложенная подготовка вариантов чужой (или восстановленной) декларации — задача модуля, вне замка."""
    remember(declaration_id, text, render_variants(ctx, text))


def forget(declaration_id):
    for key, _ in state.VARIANTS.snapshot():
        if key[0] == declaration_id:
            state.VARIANTS.try_remove(key)


# --- вставка ---


def insert(ctx, activity, occasion, items):
    """Напоминания взведённых деклараций под поводом — по сообщению на декларацию (решение владельца 02.11: не
    склеивать), не больше `max_per_insert`; без готовых вариантов — подготовка и пропуск."""
    budget = max(1, state.SETTINGS.limits.max_per_insert)
    ready = []
    for item in items:
        if len(ready) >= budget:
            break
        text = ready_variant(ctx, item)
        if text is not None:
            ready.append(reminder_message(text, item.key))
    if not ready:
        return
    with service_scope(activity):
        anchor = occasion.id
        for message in ready:
            anchor = ctx.kernel_insert_message_after_atomic(activity.id, anchor, message)


def is_agent(ctx, activity_id):
    activity = ctx.kernel_find_activity_atomic(activity_id)
    return activity if isinstance(activity, AgentActivity) else None
