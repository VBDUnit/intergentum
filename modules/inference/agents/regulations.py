# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Индивидуальные настройки агента — регулировки в ленте (концепт инференса «Индивидуальные настройки агента —
регулировки в ленте»; арх §7.1а, §8, §13, §15; канон v26.57–v26.59; ТЗ 2.2б).

Регулировка — сообщение ленты агента: мета `inference.adjust` (метка) и `inference.adjust.values` (словарь «параметр →
значение», правда для модуля), `no_forward`, `compress.disable`; текст — проза по шаблонам `[agents].templates.<язык>`,
по строке на параметр. Действующее значение параметра — ближайшая регулировка снизу вверх; наследуемый параметр,
не найденный в своей ленте, ищется у предков в пределах комнаты (восходящий поиск ядра, комната — граница).
Надбавка `sampling.<имя>_delta` не наследуется и затухает вычислением: исходная × `delta_decay`^n, n — ответы агента
ниже регулировки; по модулю меньше `delta_snap` — ноль. Строковые значения проходят `{{global.*}}` при применении.

Правленый человеком текст разбирается строго по шаблонам всех обязательных языков: шаблон режется на неизменяемые
куски и места значений, сверка — операциями со строками (данные снаружи — не через `re`)."""
import math
import string

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.entities.predicates import COND_EQUALS, MessagePredicate, SearchOptions
from kernel.render import TextRenderOptions
from modules.inference import state
from modules.inference.build import view

ADJUST_KEY = 'inference.adjust'
VALUES_KEY = 'inference.adjust.values'
SELF_INFO_KEY = 'inference.self_info'
NO_FORWARD_KEY = 'no_forward'
COMPRESS_DISABLE_KEY = 'compress.disable'
TOKEN_RECEIVING_KEY = 'inference.token_receiving'
LANGUAGE_VARIABLE = 'kernel_language'
DEFAULT_LANGUAGE = 'en'
#: Рендер значений регулировки: только `{{global.*}}`; вариативность `{a|b}` выключена — имя провайдера не случайно.
GLOBALS_ONLY = TextRenderOptions(substitute_variants=False, substitute_globals=True)

PROVIDER = 'provider'
TARGET_MODEL = 'target_model'
MAX_TOKENS = 'max_tokens_per_answer'
ECONOMY = 'economy_level'
LOGIT_BIAS = 'logit_bias'
LOGIT_BIAS_MODE = 'logit_bias_mode'
SAMPLING_PREFIX = 'sampling.'
DELTA_SUFFIX = '_delta'
MODES = ('extend', 'replace')
SOURCE_AGENT = 'agent'
SOURCE_ANCESTOR = 'ancestor'
SOURCE_PROVIDER = 'provider'
SOURCE_NONE = 'none'
OWN_ONLY = SearchOptions(stop_at_start=True)
LABELLED = MessagePredicate(meta_key=ADJUST_KEY, meta_condition=COND_EQUALS, meta_value=True)


def is_delta(name):
    return name.startswith(SAMPLING_PREFIX) and name.endswith(DELTA_SUFFIX)


def inheritable(name):
    """Таблица наследования канона: всё, кроме надбавки к выборке."""
    return not is_delta(name)


def names():
    """Все параметры регулировки в порядке вывода."""
    sampling = [SAMPLING_PREFIX + spec.name for spec in state.SAMPLING]
    return ([PROVIDER, TARGET_MODEL, MAX_TOKENS, ECONOMY] + sampling + [name + DELTA_SUFFIX for name in sampling]
            + [LOGIT_BIAS, LOGIT_BIAS_MODE])


def _spec(name):
    base = name[len(SAMPLING_PREFIX):]
    if base.endswith(DELTA_SUFFIX):
        base = base[:-len(DELTA_SUFFIX)]
    return next((spec for spec in state.SAMPLING if spec.name == base), None)


def _number(value):
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def check(name, value):
    """Годное значение параметра (строка с `{{` — как есть: подстановка при применении) либо `ValueError`."""
    templated = isinstance(value, str) and '{{' in value
    if name == PROVIDER:
        if isinstance(value, (str, dict)) or (isinstance(value, list) and value
                                              and all(isinstance(item, (str, dict)) for item in value)):
            if value:
                return value
        raise ValueError(f'регулировка «{name}»: селектор — имя, словарь или их список, получено {value!r}')
    if name == TARGET_MODEL:
        if isinstance(value, str) and value:
            return value
        raise ValueError(f'регулировка «{name}»: имя модели — непустая строка, получено {value!r}')
    if name in (MAX_TOKENS, ECONOMY):
        least = 1 if name == MAX_TOKENS else 0
        if templated or (isinstance(value, int) and not isinstance(value, bool) and value >= least):
            return value
        raise ValueError(f'регулировка «{name}»: целое ≥ {least}, получено {value!r}')
    if name == LOGIT_BIAS:
        if isinstance(value, dict) and value and all(_number(bias) for bias in value.values()):
            return {str(token): float(bias) for token, bias in value.items()}
        raise ValueError(f'регулировка «{name}»: словарь «токен → число», получено {value!r}')
    if name == LOGIT_BIAS_MODE:
        if value in MODES:
            return value
        raise ValueError(f'регулировка «{name}»: одно из {MODES}, получено {value!r}')
    if name.startswith(SAMPLING_PREFIX) and _spec(name) is not None:
        if templated or _number(value):
            return value
        raise ValueError(f'регулировка «{name}»: конечное число, получено {value!r}')
    raise ValueError(f'регулировки «{name}» нет (есть: {", ".join(names())})')


# --- проза ---

def language(ctx):
    found, value = ctx.kernel_global_try_get_atomic(LANGUAGE_VARIABLE)
    return value if found and value in state.SETTINGS.agents.templates else DEFAULT_LANGUAGE


def _templates(lang):
    return state.SETTINGS.agents.templates[lang]


def _shown(name, value):
    if name == LOGIT_BIAS:
        return ', '.join(f'{token}:{bias:g}' for token, bias in value.items())
    if isinstance(value, list):
        return ', '.join(str(item) for item in value)
    if is_delta(name) and _number(value):
        return f'{value:+g}'
    if isinstance(value, float):
        return f'{value:g}'
    return str(value)


def line(lang, name, value):
    """Строка прозы одного параметра на языке `lang`."""
    templates = _templates(lang)
    if name == ECONOMY and isinstance(value, int):
        levels = templates.economy
        return levels[min(value, len(levels) - 1)]
    if is_delta(name):
        return templates.sampling_delta.format(name=_spec(name).name, value=_shown(name, value))
    if name.startswith(SAMPLING_PREFIX):
        return templates.sampling.format(name=_spec(name).name, value=_shown(name, value))
    return getattr(templates, name).format(value=_shown(name, value))


def prose(lang, values):
    return '\n'.join(line(lang, name, value) for name, value in values.items())


def _unformat(template, text):
    """Обратная подстановка: значения мест шаблона либо `None` (не совпал). Куски — строковыми операциями."""
    pieces = list(string.Formatter().parse(template))
    out = {}
    position = 0
    for index, (literal, field, _format, _conversion) in enumerate(pieces):
        if not text.startswith(literal, position):
            return None
        position += len(literal)
        if field is None:
            continue
        following = pieces[index + 1][0] if index + 1 < len(pieces) else ''
        end = text.find(following, position) if following else len(text)
        if end < position:
            return None
        out[field] = text[position:end]
        position = end
    return out if position == len(text) else None


def _parsed(name, shown):
    """Значение из текста места шаблона по типу параметра либо `None`."""
    try:
        if name in (MAX_TOKENS, ECONOMY):
            return int(shown)
        if name == LOGIT_BIAS:
            pairs = [item.rsplit(':', 1) for item in shown.split(', ')]
            return {token: float(bias) for token, bias in pairs}
        if name == LOGIT_BIAS_MODE:
            return shown if shown in MODES else None
        if name.startswith(SAMPLING_PREFIX):
            value = float(shown)
            spec = _spec(name)
            return int(value) if spec.integer and not is_delta(name) and value.is_integer() else value
    except (TypeError, ValueError):
        return None
    if name == PROVIDER and ', ' in shown:
        return shown.split(', ')
    return shown or None


def parse_line(text):
    """`(параметр, значение)` строки прозы по шаблонам всех языков либо `None`."""
    for lang, templates in state.SETTINGS.agents.templates.items():
        for level, level_text in enumerate(templates.economy):
            if text == level_text:
                return ECONOMY, level
        for name in names():
            if name == ECONOMY:
                continue
            if is_delta(name) or name.startswith(SAMPLING_PREFIX):
                template = templates.sampling_delta if is_delta(name) else templates.sampling
                found = _unformat(template, text)
                if found is None or found.get('name') != _spec(name).name:
                    continue
            else:
                found = _unformat(getattr(templates, name), text)
                if found is None:
                    continue
            value = _parsed(name, found['value'])
            if value is not None:
                return name, value
    return None


def parse(text):
    """Словарь значений текста регулировки (каждая строка — параметр) либо `None`."""
    out = {}
    for row in text.split('\n'):
        found = parse_line(row)
        if found is None:
            return None
        out[found[0]] = found[1]
    return out or None


def keep_levels(parsed, old):
    """Уровень экономии выше последнего текста пишется последним текстом; разбор такого текста даёт последний уровень —
    прежний уровень выше него сохраняется (вердикт 20.10, вопрос 2 (б): правка не роняет 5 в 3)."""
    last = min(len(templates.economy) for templates in state.SETTINGS.agents.templates.values()) - 1
    before = old.get(ECONOMY)
    if parsed.get(ECONOMY) == last and isinstance(before, int) and before > last:
        parsed[ECONOMY] = before
    return parsed


# --- запись ---

def message(ctx, values):
    """Сообщение-регулировка (мир — автор: регулировку пишет модуль, не агент)."""
    item = Message((TextChunk(prose(language(ctx), values)),))
    item.meta.set_many(AREA_SEMILOCAL, [(ADJUST_KEY, True), (VALUES_KEY, dict(values))])
    item.meta.set_many(AREA_GLOBAL, [(NO_FORWARD_KEY, True), (COMPRESS_DISABLE_KEY, 1)])
    return item


def write(ctx, agent_id, changes):
    """Проверить и положить регулировку в конец ленты агента → id сообщения."""
    if not isinstance(changes, dict) or not changes:
        raise ValueError(f'регулировка: словарь «параметр → значение», получено {changes!r}')
    values = {name: check(name, value) for name, value in changes.items()}
    return ctx.kernel_add_message_atomic(agent_id, message(ctx, values))


def values_of(item):
    found, values = item.meta.find_visible(VALUES_KEY)
    return dict(values) if found and isinstance(values, dict) else {}


def own(ctx, agent_id):
    """Регулировки своей ленты снизу вверх: `(сообщение, значения)`."""
    found = ctx.kernel_collect_messages_ascending_atomic(agent_id, LABELLED, OWN_ONLY)
    return [(item, values_of(item)) for _activity, item in found]


# --- свёртка ---

class Effective:
    """Действующие регулировки агента: `try_get(имя) → (найдено, значение)`; источник — своя лента или предок."""

    def __init__(self, ctx, agent_id, found):
        self._ctx = ctx
        self._agent = agent_id
        self._found = found                         # имя → (значение, источник, id сообщения)

    def try_get(self, name):
        entry = self._found.get(name)
        if entry is None:
            return False, None
        value = entry[0]
        if isinstance(value, str) and '{{' in value:
            value = self._ctx.kernel_try_render_text_non_atomic(value, None, GLOBALS_ONLY)
        return True, value

    def raw(self):
        """Имя → значение как записано (без подстановки), только найденные."""
        return {name: entry[0] for name, entry in self._found.items()}

    def source(self, name):
        entry = self._found.get(name)
        return entry[1] if entry is not None else None

    def delta(self, name, messages):
        """Действующая надбавка по снимку своей ленты: исходная × decay^n; меньше снапа — `None`."""
        found, value = self.try_get(name)
        if not found or not _number(value):
            return None
        _value, _source, message_id = self._found[name]
        positions = [index for index, item in enumerate(messages) if item.id == message_id]
        if not positions:
            return None
        answers = 0
        for item in messages[positions[0] + 1:]:
            values = view.meta(item)
            if view.is_own(item, self._agent, values) and TOKEN_RECEIVING_KEY in values:
                answers += 1
        settings = state.SETTINGS.sampling
        current = value * settings.delta_decay ** answers
        return None if abs(current) < settings.delta_snap else current


def of(ctx, agent_id):
    """Свёртка регулировок агента: своя лента снизу вверх, затем предки в пределах комнаты (только наследуемые)."""
    found = {}
    for activity_id, item in ctx.kernel_collect_messages_ascending_atomic(agent_id, LABELLED, SearchOptions()):
        source = SOURCE_AGENT if activity_id == agent_id else SOURCE_ANCESTOR
        for name, value in values_of(item).items():
            if name in found or (source == SOURCE_ANCESTOR and not inheritable(name)):
                continue
            found[name] = (value, source, item.id)
    return Effective(ctx, agent_id, found)


def of_child(ctx, parent_id, changes):
    """Свёртка регулировок будущего ребёнка `parent_id` (решение архитектора 23.10, В1): свои `changes` (проверенные)
    поверх наследуемых по родословной родителя — его лента для ребёнка уже предок. Без активности и без записи."""
    if not isinstance(changes, dict):
        raise ValueError(f'регулировка: словарь «параметр → значение», получено {changes!r}')
    found = {name: (check(name, value), SOURCE_AGENT, None) for name, value in changes.items()}
    for _activity_id, item in ctx.kernel_collect_messages_ascending_atomic(parent_id, LABELLED, SearchOptions()):
        for name, value in values_of(item).items():
            if name not in found and inheritable(name):
                found[name] = (value, SOURCE_ANCESTOR, item.id)
    return Effective(ctx, None, found)


def provider_economy(provider):
    """Уровень экономии провайдера: свой либо умолчание по размещению (`[metrics].economy_default_*`)."""
    if provider.economy is not None:
        return provider.economy
    metrics = state.SETTINGS.metrics
    return metrics.economy_default_cloud if provider.placement == 'cloud' else metrics.economy_default_local


def default_provider():
    return state.PROVIDERS.get(state.PROVIDERS.default) if state.PROVIDERS.default else None


def defaults(provider):
    """Значения настроек модуля для параметров регулировки (слой «провайдер»): что задано у провайдера."""
    if provider is None:
        return {}
    out = {PROVIDER: provider.name, ECONOMY: provider_economy(provider)}
    if provider.default_model:
        out[TARGET_MODEL] = provider.default_model
    for spec in state.SAMPLING:
        value = provider.sampling.get(spec.name)
        if _number(value):
            out[SAMPLING_PREFIX + spec.name] = value
    if isinstance(provider.sampling.get(LOGIT_BIAS), dict) and provider.sampling[LOGIT_BIAS]:
        out[LOGIT_BIAS] = dict(provider.sampling[LOGIT_BIAS])
    return out


def imprint(ctx, agent_id):
    """Запечатление при рождении (`[agents].imprint_on_birth`): регулировка с действующими на этот момент
    параметрами — унаследованные поверх умолчаний модуля; надбавки не запечатлеваются."""
    values = defaults(default_provider())
    for name, value in of(ctx, agent_id).raw().items():
        if not is_delta(name):
            values[name] = value
    if values:
        write(ctx, agent_id, values)


def newborn_economy(ctx, agent_id):
    """Уровень экономии для новорождённых (`inference_set_newborn_economy`; заявка бюджетов 02.11, решение владельца
    (б)): у провайдера, которого агент выберет при рождении, задан уровень выше действующего — он пишется агенту в
    регулировку. Живых агентов это не касается по построению: зовётся только из рождения. Ниже действующего (наследованное
    наказание родителя, уровень провайдера) не опускает."""
    from modules.inference.providers import selection
    regs = of(ctx, agent_id)
    candidates, _reason = selection.chain(ctx, regs)
    if not candidates:
        return
    provider = candidates[0][0]
    found, level = state.NEWBORN_ECONOMY.try_get(provider.name)
    if not found:
        return
    has, current = regs.try_get(ECONOMY)
    current = current if has and isinstance(current, int) else provider_economy(provider)
    if level > current:
        write(ctx, agent_id, {ECONOMY: level})
