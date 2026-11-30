# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Объектная модель политики сжатия и дополнения к ней, их разбор из словаря и сборка эффективной политики (концепт
«Политика сжатия», «Дополнения к политике сжатия»; арх справки §3, §3а).

Разбор — только структура: обязательные поля, типы, «у действия есть хотя бы один триплет», у дополнения нет фаз,
лимитов и общего `on_missing`. Против реестров ядра (есть ли утверждение, анализатор, эффектор) разбор не проверяет
ничего — это делается в момент применения (концепт: удалённый модуль типа не должен ронять загрузку политики).
Незнакомый ключ — ошибка разбора: опечатка в имени поля иначе молча выключила бы настройку.

Деревья утверждений хранятся структурой из файла, как есть: собирает их исполнитель на прогон дверью ядра."""
import dataclasses

from modules.compress import aggregators

# --- нештатные ситуации ---

FAIL_POLICY = 'fail_policy'
ERROR_ASSERTION = 'error_assertion'
SKIP_PHASE = 'skip_phase'
SKIP_ACTION = 'skip_action'
ASSUME_FALSE = 'assume_false'
ASSUME_TRUE = 'assume_true'
ASSUME_ZERO = 'assume_zero'
REPLACE_WITH_STUB = 'replace_with_stub'
DELETE_CHUNKS = 'delete_chunks'
ASSERTION_OUTCOMES = (FAIL_POLICY, ERROR_ASSERTION, SKIP_PHASE, SKIP_ACTION, ASSUME_FALSE, ASSUME_TRUE)
ANALYZER_OUTCOMES = (FAIL_POLICY, SKIP_PHASE, SKIP_ACTION, ASSUME_ZERO)
PROCESSOR_OUTCOMES = (FAIL_POLICY, SKIP_PHASE, SKIP_ACTION, REPLACE_WITH_STUB, DELETE_CHUNKS)
#: Тройка устойчивости канона: удалённый модуль типа не роняет сжатие (концепт, «формула эмерджентной устойчивости»).
RESILIENT = {'assertion': ASSUME_FALSE, 'analyzer': ASSUME_ZERO, 'processor': REPLACE_WITH_STUB}
DEFAULT_STUB = '[контент {{chunk.type_help}} не поддерживается — обработчик отсутствует]'

# --- действия ---

REPLACE_EACH = 'REPLACE_EACH'
MERGE_TO_ONE = 'MERGE_TO_ONE'
DELETE = 'DELETE'
ACTION_KINDS = (REPLACE_EACH, MERGE_TO_ONE, DELETE)
SAME_AS_TARGET = 'same_as_target'
#: Цель долей окна контекста (решение архитектора 29.10).
OF_CONTEXT_WINDOW = 'of_context_window'
OF_INPUT_TOKENS = 'of_input_tokens'
SPLIT_ONCE = 'split_once'
DEFAULT_PRIORITY = 100.0
DEFAULT_MAX_USELESS = 5
DEFAULT_KEEP_IF_META = '{[текст выгружен сжатием контекста]|[содержимое выгружено при сжатии]}'


class PolicyError(ValueError):
    """Структурная кривизна файла политики или дополнения: путь до поля и что не так."""

    def __init__(self, path, message):
        self.path = path
        super().__init__(f'{path}: {message}' if path else message)


@dataclasses.dataclass(frozen=True)
class MissingBehavior:
    """Что делать, если в точке применения нет утверждения, анализатора или обработчика. `None` у поля — «как у
    уровня выше» (действие → фаза → политика); у политики пустых полей нет (умолчание — тройка устойчивости)."""
    assertion: str | None = None
    analyzer: str | None = None
    processor: str | None = None
    stub_template: str | None = None

    def over(self, outer):
        """Своё поверх `outer`: заданные поля — свои, остальные — внешние."""
        return MissingBehavior(*(own if own is not None else theirs for own, theirs in zip(
            dataclasses.astuple(self), dataclasses.astuple(outer))))


POLICY_MISSING_DEFAULT = MissingBehavior(stub_template=DEFAULT_STUB, **RESILIENT)


@dataclasses.dataclass(frozen=True)
class ContextShare:
    """Цель — доля окна контекста (`target_value: { of_context_window: доля }`): число выходит в прогоне — доля окна
    модели агента, чью ленту жмут, а без агента или без ответа инференса — доля условного окна
    `[limits].default_context_window`."""
    share: float


@dataclasses.dataclass(frozen=True)
class InputTokensShare:
    """Доля начального значения токенной метрики с абсолютными границами."""
    share: float
    min_tokens: int
    max_tokens: int


@dataclasses.dataclass(frozen=True)
class TargetMetric:
    """Целевая метрика: какие чанки (утверждение), чем мерить (анализатор с параметрами либо `tokens` — дверь ядра
    «токены чанка»), как обобщить, до скольки (число либо `ContextShare`)."""
    chunk_assertion: object
    analyzer: str | None
    aggregator: aggregators.Aggregator
    target_value: object
    parameters: dict = dataclasses.field(default_factory=dict)
    meta: dict = dataclasses.field(default_factory=dict)
    source: str | None = None
    tokens: bool = False


@dataclasses.dataclass(frozen=True)
class BatchLimitTriplet:
    """Триплет ограничения пачки: анализатор (с параметрами) либо `tokens`, обобщение, утверждение «пачка переполнена»."""
    analyzer: str | None
    aggregator: aggregators.Aggregator
    overflow_assertion: object
    parameters: dict = dataclasses.field(default_factory=dict)
    tokens: bool = False


@dataclasses.dataclass(frozen=True)
class GroupKey:
    """Вторая ступень отбора действия (`except_latest_by`, решение владельца 05.11): анализатор (с параметрами) даёт
    чанку ключ группы — строку или число; из отобранных утверждением в каждой группе последний по положению в наборе
    действие не трогает («все версии, кроме последней»)."""
    analyzer: str
    parameters: dict = dataclasses.field(default_factory=dict)


@dataclasses.dataclass(frozen=True)
class CompressionAction:
    chunk_assertion: object
    batch_limits: tuple
    kind: str
    effector: str | None = None
    parameters: dict = dataclasses.field(default_factory=dict)
    priority: float = DEFAULT_PRIORITY
    on_missing: MissingBehavior | None = None
    placeholder_template: str | None = None
    per_chunk_caption_template: str | None = None
    attachment_caption_template: str | None = None
    input_caption_template: str | None = None
    result_caption_template: str | None = None
    result_meta_pairs: dict = dataclasses.field(default_factory=dict)
    keep_if_meta: bool = False
    keep_if_meta_template: str = DEFAULT_KEEP_IF_META
    model_selector: object = None
    meta: dict = dataclasses.field(default_factory=dict)
    #: Вторая ступень отбора: из отобранных утверждением — кроме последнего в каждой группе (`None` — все отобранные).
    except_latest_by: GroupKey | None = None
    on_context_overflow: str | None = None
    once_per_phase: bool = False
    #: Откуда действие: `None` — сама политика, иначе — модуль, чьё дополнение его вложило (отчёт, порядок).
    source: str | None = None


@dataclasses.dataclass(frozen=True)
class Phase:
    max_iterations: int
    actions: tuple
    max_useless_iterations: int = DEFAULT_MAX_USELESS
    on_missing: MissingBehavior | None = None
    meta: dict = dataclasses.field(default_factory=dict)


@dataclasses.dataclass(frozen=True)
class Contribution:
    """Вклад дополнения в эффективную политику — для отчёта: источник, файл, сколько действий по фазам и целей."""
    source: str
    name: str
    actions_by_phase: tuple
    targets: int


@dataclasses.dataclass(frozen=True)
class CompressionPolicy:
    phases: tuple
    targets: tuple = ()
    on_missing: MissingBehavior = POLICY_MISSING_DEFAULT
    extensible: bool = False
    meta: dict = dataclasses.field(default_factory=dict)
    #: Эффективный состав: вживлённые дополнения (пусто у политики, исполняемой как написана).
    composition: tuple = ()
    preserve_binary_originals: bool = True

    @property
    def name(self):
        return self.meta.get('name')

    def missing_for(self, phase, action=None):
        """Действующая инструкция нештатных ситуаций: действие → фаза → политика."""
        behavior = self.on_missing
        if phase.on_missing is not None:
            behavior = phase.on_missing.over(behavior)
        if action is not None and action.on_missing is not None:
            behavior = action.on_missing.over(behavior)
        return behavior


@dataclasses.dataclass(frozen=True)
class CompressionAddition:
    targets: tuple
    contributions: tuple                     # пары (номер фазы с единицы, CompressionAction)
    meta: dict = dataclasses.field(default_factory=dict)

    @property
    def name(self):
        return self.meta.get('name')


# --- разбор ---

def _join(path, key):
    if isinstance(key, int):
        return f'{path}[{key}]'
    return f'{path}.{key}' if path else key


def _table(value, path):
    if not isinstance(value, dict):
        raise PolicyError(path, f'ожидалась таблица, получено {type(value).__name__}')
    for key in value:
        if not isinstance(key, str):
            raise PolicyError(path, f'ключ таблицы — строка, получено {key!r}')
    return value


def _known(table, path, allowed):
    unknown = sorted(set(table) - set(allowed))
    if unknown:
        raise PolicyError(path, f'незнакомые поля {unknown}; допустимы {sorted(allowed)}')


def _required(table, key, path):
    if key not in table:
        raise PolicyError(_join(path, key), 'обязательное поле отсутствует')
    return table[key]


def _text(value, path, *, empty=False):
    if not isinstance(value, str) or (not empty and not value.strip()):
        raise PolicyError(path, 'ожидалась непустая строка' if not empty else 'ожидалась строка')
    return value


def _optional_text(table, key, path):
    value = table.get(key)
    return None if value is None else _text(value, _join(path, key), empty=True)


def _integer(value, path, minimum):
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise PolicyError(path, f'ожидалось целое не меньше {minimum}')
    return value


def _flag(value, path):
    if not isinstance(value, bool):
        raise PolicyError(path, 'ожидалось true или false')
    return value


def _list(value, path):
    if not isinstance(value, list):
        raise PolicyError(path, f'ожидался список, получено {type(value).__name__}')
    return value


def _dict_field(table, key, path):
    value = table.get(key)
    if value is None:
        return {}
    return dict(_table(value, _join(path, key)))


def _assertion(value, path):
    """Дерево утверждения — структурой (`{assert = …, …}`) или голым именем; собирается при исполнении."""
    if isinstance(value, str):
        return _text(value, path)
    if isinstance(value, dict):
        return _table(value, path)
    raise PolicyError(path, 'утверждение — таблица с полем assert или имя утверждения')


def _aggregator(value, path):
    table = _table(value, path)
    _known(table, path, ('kind', 'type'))
    kind = _text(_required(table, 'kind', path), _join(path, 'kind')).upper()
    number_type = _text(table.get('type', aggregators.INT), _join(path, 'type')).lower()
    try:
        return aggregators.Aggregator(kind, number_type)
    except ValueError as error:
        raise PolicyError(path, str(error)) from None


def _choice(value, path, allowed):
    _text(value, path)
    if value not in allowed:
        raise PolicyError(path, f'одно из {allowed}, получено {value!r}')
    return value


def parse_missing(value, path, *, complete=False):
    table = _table(value, path)
    _known(table, path, ('assertion', 'analyzer', 'processor', 'stub_template'))
    behavior = MissingBehavior(
        assertion=None if table.get('assertion') is None else _choice(table['assertion'], _join(path, 'assertion'),
                                                                      ASSERTION_OUTCOMES),
        analyzer=None if table.get('analyzer') is None else _choice(table['analyzer'], _join(path, 'analyzer'),
                                                                    ANALYZER_OUTCOMES),
        processor=None if table.get('processor') is None else _choice(table['processor'], _join(path, 'processor'),
                                                                      PROCESSOR_OUTCOMES),
        stub_template=None if table.get('stub_template') is None else _text(table['stub_template'],
                                                                            _join(path, 'stub_template')))
    return behavior.over(POLICY_MISSING_DEFAULT) if complete else behavior


def _measure(table, path):
    """Чем мерить чанк: `(анализатор, параметры, tokens)`. Ровно одно из двух — имя эффектора-анализатора либо
    `tokens: true` (дверь ядра «токены чанка» наравне с анализатором; решение архитектора 28.10); у двери параметров
    нет."""
    tokens = _flag(table.get('tokens', False), _join(path, 'tokens'))
    if tokens == ('analyzer' in table):
        raise PolicyError(path, 'чем мерить — ровно одно из двух: analyzer (имя анализатора) или tokens: true '
                                '(дверь ядра «токены чанка»)')
    if tokens:
        if 'parameters' in table:
            raise PolicyError(_join(path, 'parameters'), 'у двери ядра «токены чанка» параметров нет')
        return None, {}, True
    return (_text(table['analyzer'], _join(path, 'analyzer')), _dict_field(table, 'parameters', path), False)


def _target_value(raw, aggregator, tokens, path):
    """Число, доля окна или доля исходной суммы токенов."""
    if isinstance(raw, dict):
        if OF_INPUT_TOKENS in raw:
            _known(raw, path, (OF_INPUT_TOKENS, 'min_tokens', 'max_tokens'))
            if not tokens or aggregator.kind != aggregators.SUM or aggregator.type != aggregators.INT:
                raise PolicyError(path, f'{OF_INPUT_TOKENS} требует tokens: true, SUM и тип int')
            share = _required(raw, OF_INPUT_TOKENS, path)
            if isinstance(share, bool) or not isinstance(share, (int, float)) or not 0 < share <= 1:
                raise PolicyError(_join(path, OF_INPUT_TOKENS), 'доля должна быть больше 0 и не больше 1')
            lower = _integer(_required(raw, 'min_tokens', path), _join(path, 'min_tokens'), 1)
            upper = _integer(_required(raw, 'max_tokens', path), _join(path, 'max_tokens'), lower)
            return InputTokensShare(float(share), lower, upper)
        _known(raw, path, (OF_CONTEXT_WINDOW,))
        share = _required(raw, OF_CONTEXT_WINDOW, path)
        if isinstance(share, bool) or not isinstance(share, (int, float)) or not share > 0:
            raise PolicyError(_join(path, OF_CONTEXT_WINDOW), f'доля окна — число больше 0, получено {share!r}')
        return ContextShare(float(share))
    try:
        return aggregators.parse_number(raw, aggregator.type)
    except (ValueError, aggregators.MetricValueError) as error:
        raise PolicyError(path, str(error)) from None


def _target(value, path):
    table = _table(value, path)
    _known(table, path, ('meta', 'chunk_assertion', 'analyzer', 'tokens', 'parameters', 'aggregator', 'target_value'))
    aggregator = _aggregator(_required(table, 'aggregator', path), _join(path, 'aggregator'))
    analyzer, parameters, tokens = _measure(table, path)
    target_value = _target_value(_required(table, 'target_value', path), aggregator, tokens, _join(path, 'target_value'))
    return TargetMetric(chunk_assertion=_assertion(_required(table, 'chunk_assertion', path),
                                                   _join(path, 'chunk_assertion')),
                        analyzer=analyzer, aggregator=aggregator, target_value=target_value,
                        parameters=parameters, tokens=tokens, meta=_dict_field(table, 'meta', path))


def _triplet(value, path):
    table = _table(value, path)
    _known(table, path, ('analyzer', 'tokens', 'parameters', 'aggregator', 'overflow_assertion'))
    analyzer, parameters, tokens = _measure(table, path)
    return BatchLimitTriplet(analyzer=analyzer,
                             aggregator=_aggregator(_required(table, 'aggregator', path), _join(path, 'aggregator')),
                             overflow_assertion=_assertion(_required(table, 'overflow_assertion', path),
                                                           _join(path, 'overflow_assertion')),
                             parameters=parameters, tokens=tokens)


_ACTION_FIELDS = ('meta', 'on_missing', 'chunk_assertion', 'batch_limits', 'kind', 'effector', 'parameters', 'priority',
                  'placeholder_template', 'per_chunk_caption_template', 'result_caption_template', 'result_meta_pairs',
                  'keep_if_meta', 'keep_if_meta_template', 'model_selector', 'except_latest_by',
                  'attachment_caption_template', 'input_caption_template', 'on_context_overflow', 'once_per_phase')


def _group_key(value, path):
    table = _table(value, path)
    _known(table, path, ('analyzer', 'parameters'))
    return GroupKey(analyzer=_text(_required(table, 'analyzer', path), _join(path, 'analyzer')),
                    parameters=_dict_field(table, 'parameters', path))


def _action(value, path):
    table = _table(value, path)
    _known(table, path, _ACTION_FIELDS)
    kind = _text(_required(table, 'kind', path), _join(path, 'kind')).upper()
    if kind not in ACTION_KINDS:
        raise PolicyError(_join(path, 'kind'), f'одно из {ACTION_KINDS}, получено {table["kind"]!r}')
    if 'attachment_caption_template' in table and kind != REPLACE_EACH:
        raise PolicyError(_join(path, 'attachment_caption_template'), 'подпись вложения допустима только при замене')
    input_caption = _optional_text(table, 'input_caption_template', path)
    overflow = _optional_text(table, 'on_context_overflow', path)
    if input_caption is not None and kind != MERGE_TO_ONE:
        raise PolicyError(_join(path, 'input_caption_template'), 'подпись входа допустима только при слиянии')
    if overflow is not None and (overflow != SPLIT_ONCE or kind != MERGE_TO_ONE):
        raise PolicyError(_join(path, 'on_context_overflow'), f'{SPLIT_ONCE} допустим только при слиянии')
    effector = table.get('effector')
    if effector is not None:
        effector = _text(effector, _join(path, 'effector'))
    elif kind != DELETE:
        raise PolicyError(_join(path, 'effector'), f'у действия {kind} эффектор обязателен')
    limits_path = _join(path, 'batch_limits')
    limits = _list(_required(table, 'batch_limits', path), limits_path)
    if not limits:
        raise PolicyError(limits_path, 'у действия должен быть хотя бы один триплет ограничения пачки')
    priority = table.get('priority', DEFAULT_PRIORITY)
    if isinstance(priority, bool) or not isinstance(priority, (int, float)):
        raise PolicyError(_join(path, 'priority'), 'приоритет — число')
    selector = table.get('model_selector')
    if selector is not None and selector != SAME_AS_TARGET and not isinstance(selector, dict):
        raise PolicyError(_join(path, 'model_selector'), f'«{SAME_AS_TARGET}» или таблица селектора модели')
    keep_template = table.get('keep_if_meta_template', DEFAULT_KEEP_IF_META)
    _text(keep_template, _join(path, 'keep_if_meta_template'))
    return CompressionAction(
        chunk_assertion=_assertion(_required(table, 'chunk_assertion', path), _join(path, 'chunk_assertion')),
        batch_limits=tuple(_triplet(item, _join(limits_path, index)) for index, item in enumerate(limits)),
        kind=kind, effector=effector, parameters=_dict_field(table, 'parameters', path), priority=float(priority),
        on_missing=None if table.get('on_missing') is None else parse_missing(table['on_missing'],
                                                                              _join(path, 'on_missing')),
        placeholder_template=_optional_text(table, 'placeholder_template', path),
        per_chunk_caption_template=_optional_text(table, 'per_chunk_caption_template', path),
        attachment_caption_template=_optional_text(table, 'attachment_caption_template', path),
        input_caption_template=input_caption, on_context_overflow=overflow,
        once_per_phase=_flag(table.get('once_per_phase', False), _join(path, 'once_per_phase')),
        result_caption_template=_optional_text(table, 'result_caption_template', path),
        result_meta_pairs=_dict_field(table, 'result_meta_pairs', path),
        keep_if_meta=_flag(table.get('keep_if_meta', False), _join(path, 'keep_if_meta')),
        keep_if_meta_template=keep_template, model_selector=selector, meta=_dict_field(table, 'meta', path),
        except_latest_by=None if table.get('except_latest_by') is None else _group_key(
            table['except_latest_by'], _join(path, 'except_latest_by')))


def _phase(value, path):
    table = _table(value, path)
    _known(table, path, ('meta', 'on_missing', 'max_iterations', 'max_useless_iterations', 'actions'))
    actions_path = _join(path, 'actions')
    actions = _list(table.get('actions', []), actions_path)
    return Phase(max_iterations=_integer(_required(table, 'max_iterations', path), _join(path, 'max_iterations'), 1),
                 max_useless_iterations=_integer(table.get('max_useless_iterations', DEFAULT_MAX_USELESS),
                                                 _join(path, 'max_useless_iterations'), 1),
                 actions=tuple(_action(item, _join(actions_path, index)) for index, item in enumerate(actions)),
                 on_missing=None if table.get('on_missing') is None else parse_missing(table['on_missing'],
                                                                                       _join(path, 'on_missing')),
                 meta=_dict_field(table, 'meta', path))


def _targets(table):
    targets = _list(table.get('targets', []), 'targets')
    return tuple(_target(item, _join('targets', index)) for index, item in enumerate(targets))


def parse_policy(value):
    """Словарь файла политики → `CompressionPolicy`; кривизна структуры — `PolicyError` с путём до поля."""
    table = _table(value, '')
    _known(table, '', ('meta', 'extensible', 'on_missing', 'targets', 'phases', 'preserve_binary_originals'))
    phases = _list(_required(table, 'phases', ''), 'phases')
    if not phases:
        raise PolicyError('phases', 'у политики должна быть хотя бы одна фаза')
    return CompressionPolicy(
        phases=tuple(_phase(item, _join('phases', index)) for index, item in enumerate(phases)),
        targets=_targets(table),
        on_missing=(POLICY_MISSING_DEFAULT if table.get('on_missing') is None
                    else parse_missing(table['on_missing'], 'on_missing', complete=True)),
        extensible=_flag(table.get('extensible', False), 'extensible'), meta=_dict_field(table, 'meta', ''),
        preserve_binary_originals=_flag(table.get('preserve_binary_originals', True), 'preserve_binary_originals'))


#: Этажи политики, которых у дополнения нет по формату (арх справки §3а): дополнение вкладывает тактику, но не
#: перекраивает фазы и терпение политики.
_POLICY_ONLY = ('phases', 'on_missing', 'max_iterations', 'max_useless_iterations', 'extensible',
                'preserve_binary_originals')


def parse_addition(value):
    """Словарь файла дополнения → `CompressionAddition`. Поля политики (фазы, лимиты, общий `on_missing`) —
    `PolicyError`: дополнение не политика."""
    table = _table(value, '')
    forbidden = sorted(set(table) & set(_POLICY_ONLY))
    if forbidden:
        raise PolicyError('', f'у дополнения нет полей {forbidden} по формату: дополнение — не политика, фазы и '
                              f'терпение задаёт политика')
    _known(table, '', ('meta', 'targets', 'contributions'))
    path = 'contributions'
    contributions = []
    for index, item in enumerate(_list(table.get('contributions', []), path)):
        item_path = _join(path, index)
        entry = _table(item, item_path)
        _known(entry, item_path, ('phase', 'action'))
        contributions.append((_integer(_required(entry, 'phase', item_path), _join(item_path, 'phase'), 1),
                              _action(_required(entry, 'action', item_path), _join(item_path, 'action'))))
    targets = _targets(table)
    if not contributions and not targets:
        raise PolicyError('', 'у дополнения должна быть хотя бы одна цель или один вклад')
    return CompressionAddition(targets=targets, contributions=tuple(contributions),
                               meta=_dict_field(table, 'meta', ''))


def fragile_actions(addition):
    """Вклады дополнения, чей `on_missing` отклоняется от тройки устойчивости, — `(номер вклада, поле, значение)`.
    Не ошибка (автор вправе), но при удалении чужого модуля такое сжатие будет падать (арх справки §3а)."""
    found = []
    for index, (_phase_number, action) in enumerate(addition.contributions):
        behavior = action.on_missing
        if behavior is None:
            continue
        for field, resilient in RESILIENT.items():
            value = getattr(behavior, field)
            if value is not None and value != resilient:
                found.append((index, field, value))
    return tuple(found)


# --- сборка эффективной политики ---

def merge(policy, additions):
    """Политика + дополнения (`(источник, файл, CompressionAddition)`) → эффективная политика одного прогона.

    Цели — конкатенация (сначала политики). Вклад — в фазу своего номера; номер больше числа фаз — в последнюю. Внутри
    фазы действия упорядочены по приоритету (больше — раньше); при равном — действия политики первыми, дополнения между
    собой — по алфавиту источников, затем файлов (порядок сканирования на сборку не влияет). Фазы, лимиты и `on_missing` политики не
    трогаются. Без флага `extensible` политика возвращается как есть."""
    if not policy.extensible:
        return policy
    ordered = sorted(additions, key=lambda item: (item[0], item[1]))
    last = len(policy.phases) - 1
    extra = [[] for _ in policy.phases]
    targets = list(policy.targets)
    composition = []
    for source, label, addition in ordered:
        targets.extend(dataclasses.replace(target, source=source) for target in addition.targets)
        counts = [0] * len(policy.phases)
        for phase_number, action in addition.contributions:
            index = min(phase_number, last + 1) - 1
            extra[index].append(dataclasses.replace(action, source=source))
            counts[index] += 1
        composition.append(Contribution(source=source, name=label, actions_by_phase=tuple(counts),
                                        targets=len(addition.targets)))
    phases = []
    for phase, contributed in zip(policy.phases, extra):
        ranked = [(-action.priority, 0, '', position, action) for position, action in enumerate(phase.actions)]
        ranked += [(-action.priority, 1, action.source, position, action) for position, action in enumerate(contributed)]
        ranked.sort(key=lambda item: item[:4])
        phases.append(dataclasses.replace(phase, actions=tuple(item[4] for item in ranked)))
    return dataclasses.replace(policy, phases=tuple(phases), targets=tuple(targets), composition=tuple(composition))
