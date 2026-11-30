# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Знание о моделях и диалектах (арх §4.1–§4.2; ТЗ 2.2 §2.6): таблица диалектов `data/dialects.toml` — данные, не код;
слитая карточка модели — слой (1) ручного оверрайда `[models.<имя>]`, слой (3) карточной базы (рекомендованная выборка
производителя: пользовательские файлы `[knowledge].card_files`, затем встроенная `data/models.toml`; заход 2.2в) и
слой (4) консервативного умолчания диалекта; слой (2) живого опроса (ТЗ 2.2д §2) — сведения поставщика о модели
(`families/catalogs.py::ModelFacts`): окно загруженной модели и модальности, между оператором и карточками."""
import dataclasses
import os
import tomllib

from kernel.acts import names as act_names
from modules.inference.providers.families import catalogs

DIALECTS_FILE = os.path.join('data', 'dialects.toml')
#: Консервативное окно контекста, когда о модели не известно ничего (арх §4.1 слой 4).
DEFAULT_CONTEXT_WINDOW = 8192
#: Консервативные модальности входа, когда о модели не известно ничего: только текст — картинку модель получает,
#: только если оператор или карточка сказали, что она видит.
DEFAULT_MODALITIES = ('text',)


@dataclasses.dataclass(frozen=True)
class DialectQuirks:
    name: str
    tools_placement: str = 'system_text'
    mid_system: str = 'to_user'
    merge_consecutive: bool = True
    requires_reasoning_echo: bool = False
    tool_result_error_flag: bool = False
    call_id_prefix: str = 'call_'
    call_id_length: int = 0
    max_tokens_field: str = 'max_tokens'
    default_max_tokens: int = 0         # предел ответа, когда протокол его требует, а регулировка и модель молчат
    reasoning_style: str = 'none'
    tool_choice_mode: str = ''
    template_error_is_client: bool = False
    stream_error_in_body: bool = False
    #: Признаки плохого запроса в теле события ошибки потока: есть — отказ окончательный, нет — сбой движка, повтор.
    body_error_final_signs: tuple = ()
    keep_special_tokens: bool = False
    stream_usage_optin: bool = False
    sse_comment_skip: bool = False
    temp_zero_workaround: float = 0.0   # Groq: температура 0 → это значение (0 сервер отвергает); 0.0 — как есть
    auth_header: str = ''               # заголовок ключа вместо `Authorization: Bearer` (Azure — `api-key`)
    usage_container: str = ''           # объект чанка, где лежит usage вместо верхнего уровня (Groq — `x_groq`)
    field_whitelist: tuple = ()           # пусто — диалект берёт любые поля сэмплинга (Groq: неизвестное поле → 400)
    supports_top_k: bool = False          # подтверждённая поддержка top_k у диалекта без белого списка
    active_model_only: bool = False       # авторежим по подтверждённой загрузке
    running_source: str = ''             # отдельный опрос загруженных моделей, если он нужен
    models_sources: tuple = ()            # источники списка моделей по порядку (`families/catalogs.py`); пусто — openai
    #: Способ доделать оборванный ответ, если запись оператора о модели не назвала свой (арх §17а); `none` — не умеет.
    continuation_style: str = 'none'


@dataclasses.dataclass(frozen=True)
class ModelInfo:
    name: str
    context_window: int
    max_output: int
    tools_placement: str
    continuation_style: str
    #: Выборка модели: параметр → значение, параметр → источник `model` | `local_default` | `card`.
    sampling: dict = dataclasses.field(default_factory=dict)
    sampling_sources: dict = dataclasses.field(default_factory=dict)
    #: Адрес карточки производителя, давшей выборку; пусто — карточка не подошла.
    card_source: str = ''
    #: Модальности входа и разделы пределов контента по модальностям (§4.1; разделы инференс не интерпретирует).
    modalities: tuple = DEFAULT_MODALITIES
    limits: dict = dataclasses.field(default_factory=dict)
    prices: dict = dataclasses.field(default_factory=dict)      # с ключом `source`: адрес карточки или `model`
    #: Окно сказали оператор или поставщик; `False` — `context_window` лишь консервативное умолчание (решение 03.11).
    context_window_known: bool = False
    modalities_source: str = ''
    base_name: str = ''


def load_dialects(ctx, folder):
    """Таблица диалектов из файла модуля синхронным актом (`init` — вне замка); неизвестное поле — ошибка загрузки."""
    path = os.path.join(folder, DIALECTS_FILE)
    raw = ctx.kernel_get_act_atomic(act_names.FS_FILE_READ_ACT_NAME).run(path).value
    table = tomllib.loads(raw.decode('utf-8'))
    known = {field.name for field in dataclasses.fields(DialectQuirks)} - {'name'}
    out = {}
    for name, values in table.items():
        unknown = set(values) - known
        if unknown:
            raise ValueError(f'{DIALECTS_FILE}: диалект «{name}» — неизвестные поля {sorted(unknown)}')
        out[name] = DialectQuirks(name=name, **{key: tuple(value) if isinstance(value, list) else value
                                                for key, value in values.items()})
        catalogs.running_source_of(out[name].running_source)
        catalogs.sources_of(out[name].models_sources)    # неизвестный источник — ошибка загрузки
    return out


SAMPLING_FILE = os.path.join('data', 'sampling.toml')


@dataclasses.dataclass(frozen=True)
class SamplingRange:
    name: str
    min: float
    max: float
    integer: bool = False


def load_sampling(ctx, folder):
    """Параметры сэмплинга и их диапазоны из файла модуля (порядок файла — порядок в запросе)."""
    path = os.path.join(folder, SAMPLING_FILE)
    raw = ctx.kernel_get_act_atomic(act_names.FS_FILE_READ_ACT_NAME).run(path).value
    return tuple(SamplingRange(name=name, **values) for name, values in tomllib.loads(raw.decode('utf-8')).items())


CARDS_FILE = os.path.join('data', 'models.toml')
CARD_FIELDS = frozenset({'match', 'source', 'note', 'sampling', 'prices', 'modalities'})
#: Цены модели за 1 млн токенов (заявка бюджетов 02.11 — «автоденьги»): вход, выход, чтение и запись кеша; у цены —
#: валюта и дата (цены устаревают — дата обязательна, чтобы видеть, насколько).
PRICE_RATES = ('input', 'output', 'cached_read', 'cache_write')
PRICE_REQUIRED = ('input', 'output', 'currency', 'date')
SOURCE_MODEL = 'model'
SOURCE_CARD = 'card'
SOURCE_LOCAL_DEFAULT = 'local_default'


@dataclasses.dataclass(frozen=True)
class Card:
    """Карточка модели или семейства: шаблоны имени (деревья `str.matches_wildcard`), адрес карточки производителя,
    пояснение, рекомендованная выборка."""
    match: tuple
    source: str
    note: str
    sampling: dict
    trees: tuple
    prices: dict = dataclasses.field(default_factory=dict)

    modalities: tuple = ()

    def fits(self, name):
        return any(tree.check(name) is True for tree in self.trees)


def check_sampling(where, values, ranges):
    """Выборка карточки или записи оператора: известные параметры в своих диапазонах (`data/sampling.toml`)."""
    if not isinstance(values, dict):
        raise ValueError(f'{where}: sampling — таблица «параметр → значение», получено {type(values).__name__}')
    known = {spec.name: spec for spec in ranges}
    for name, value in values.items():
        spec = known.get(name)
        if spec is None:
            raise ValueError(f'{where}: параметра выборки «{name}» нет (есть: {", ".join(known)})')
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not spec.min <= value <= spec.max:
            raise ValueError(f'{where}: {name} = {value!r} — нужно число от {spec.min} до {spec.max}')
    return dict(values)


def check_prices(where, values):
    """Цены карточки или записи оператора: ставки — неотрицательные числа, валюта — код из трёх латинских букв, дата —
    `ГГГГ-ММ-ДД`; без валюты, даты, входа или выхода — ошибка (цена без валюты и даты не цена)."""
    if not isinstance(values, dict):
        raise ValueError(f'{where}: prices — таблица, получено {type(values).__name__}')
    if not values:
        return {}
    unknown = set(values) - set(PRICE_RATES) - {'currency', 'date'}
    if unknown:
        raise ValueError(f'{where}: prices — неизвестные поля {sorted(unknown)} (есть: {", ".join(PRICE_RATES)}, '
                         f'currency, date)')
    missing = [name for name in PRICE_REQUIRED if name not in values]
    if missing:
        raise ValueError(f'{where}: prices — нет {", ".join(missing)}')
    for name in PRICE_RATES:
        value = values.get(name)
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0
                                  or value != value):
            raise ValueError(f'{where}: prices.{name} = {value!r} — нужно неотрицательное число за 1 млн токенов')
    currency = values['currency']
    if not (isinstance(currency, str) and len(currency) == 3 and currency.isascii() and currency.isalpha()
            and currency.isupper()):
        raise ValueError(f'{where}: prices.currency = {currency!r} — код валюты из трёх заглавных латинских букв')
    date = values['date']
    parts = date.split('-') if isinstance(date, str) else ()
    if not (len(parts) == 3 and [len(part) for part in parts] == [4, 2, 2] and all(part.isdigit() for part in parts)
            and 1 <= int(parts[1]) <= 12 and 1 <= int(parts[2]) <= 31):
        raise ValueError(f'{where}: prices.date = {date!r} — дата цены ГГГГ-ММ-ДД')
    return {name: (float(value) if name in PRICE_RATES else value) for name, value in values.items()}


def _cards_of(ctx, path, where, ranges):
    raw = ctx.kernel_get_act_atomic(act_names.FS_FILE_READ_ACT_NAME).run(path).value
    out = []
    for index, card in enumerate(tomllib.loads(raw.decode('utf-8')).get('cards', ())):
        label = f'{where}, карточка №{index + 1}'
        unknown = set(card) - CARD_FIELDS
        if unknown:
            raise ValueError(f'{label}: неизвестные поля {sorted(unknown)}')
        match = card.get('match')
        if not match or not isinstance(match, list) or not all(isinstance(item, str) and item for item in match):
            raise ValueError(f'{label}: match — непустой список шаблонов имени модели')
        source = card.get('source')
        if not isinstance(source, str) or not source:
            raise ValueError(f'{label}: нет source — адреса карточки производителя')
        modalities = card.get('modalities', [])
        if not isinstance(modalities, list) or not all(isinstance(kind, str) and kind for kind in modalities):
            raise ValueError(f'{label}: modalities — список имён входных модальностей')
        trees = tuple(ctx.kernel_parse_assertion_tree_non_atomic(
            {'assert': 'str.matches_wildcard', 'pattern': pattern.lower()}, 'structure') for pattern in match)
        out.append(Card(match=tuple(match), source=source, note=str(card.get('note', '')),
                        sampling=check_sampling(label, card.get('sampling', {}), ranges), trees=trees,
                        prices=check_prices(label, card.get('prices', {})), modalities=tuple(modalities)))
    return out


def load_cards(ctx, folder, settings, ranges):
    """Карточная база (`init`, синхронными актами): пользовательские файлы по порядку, затем встроенная; записи
    оператора `[models.<имя>].sampling` проверяются здесь же. Битая карточка — ошибка загрузки с её номером."""
    for name, override in settings.models.items():
        check_sampling(f'[models.{name}]', override.sampling, ranges)
        check_prices(f'[models.{name}]', override.prices)
    out = []
    for path in settings.knowledge.card_files:
        out += _cards_of(ctx, path, path, ranges)
    out += _cards_of(ctx, os.path.join(folder, CARDS_FILE), CARDS_FILE, ranges)
    return tuple(out)


def card_of(cards, model):
    """Первая подошедшая карточка (имя — без регистра) либо `None`."""
    name = model.lower()
    for card in cards:
        if card.fits(name):
            return card
    return None


def model_info(settings, quirks, model, cards=(), live=None, *, placement=''):
    """Слитая карточка: оверрайд оператора поверх живого опроса (`live` — `ModelFacts` или `None`), карточной базы и
    умолчаний диалекта. Общие настройки локального сэмплинга выше рекомендаций карточки и ниже оверрайда оператора.
    Живой слой молчит, где поставщик не сказал: окно `0`, модальности пусто."""
    base_name = live.base_name if live is not None else ''
    override = settings.models.get(model) or settings.models.get(base_name)
    card = card_of(cards, base_name or model) if model else None
    sampling = dict(card.sampling) if card else {}
    sources = dict.fromkeys(sampling, SOURCE_CARD)
    if placement == 'local':
        supported = quirks.field_whitelist or (('temperature', 'top_k') if quirks.supports_top_k else ('temperature',))
        for name, value in settings.sampling.local_defaults.items():
            if name in supported:
                sampling[name] = value
                sources[name] = SOURCE_LOCAL_DEFAULT
    if override:
        sampling.update(override.sampling)
        sources.update(dict.fromkeys(override.sampling, SOURCE_MODEL))
    known = bool(override and override.context_window) or bool(live is not None and live.context_window)
    window = (override.context_window if override and override.context_window
              else live.context_window if live is not None and live.context_window else DEFAULT_CONTEXT_WINDOW)
    modalities, modalities_source = DEFAULT_MODALITIES, ''
    for record, source in ((override, SOURCE_MODEL), (live, 'provider'), (card, SOURCE_CARD)):
        if record is not None and record.modalities:
            modalities, modalities_source = tuple(record.modalities), source
            break
    return ModelInfo(name=model, context_window=window,
                     max_output=override.max_output if override else 0,
                     tools_placement=(override.tools_placement if override and override.tools_placement
                                      else quirks.tools_placement),
                     continuation_style=(override.continuation_style if override and override.continuation_style
                                         else quirks.continuation_style),
                     sampling=sampling, sampling_sources=sources, card_source=card.source if card else '',
                     modalities=modalities,
                     limits=dict(override.limits) if override else {},
                     prices=_prices(override, card), context_window_known=known, base_name=base_name,
                     modalities_source=modalities_source)


def _prices(override, card):
    """Цены: запись оператора выше карточки (цены устаревают); у цены — её источник."""
    if override is not None and override.prices:
        return {**check_prices('[models]', override.prices), 'source': SOURCE_MODEL}
    if card is not None and card.prices:
        return {**card.prices, 'source': card.source}
    return {}
