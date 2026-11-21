# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейты регистрации эффектора (концепт и арх 043 §2–§4, «Конвенция имён»; ТЗ 1.11г §2.5; записка §4).

Каждый гейт — диагностируемый отказ `EffectorRegistrationError` с именем эффектора и причиной; тихих исправлений нет.
Имя — `вид_тип_операция`: первое слово — вид из паспорта (`extractor` — только у обработчика); единственное именное
исключение — анализатор токенов `get_<подсказка>_tokens`: его зовут синхронные функции токенов менеджера, поэтому он
синхронный и исполняется в процессе. Кодировщик и декодировщик — только в пуле. `routable` — у кодировщика,
декодировщика, конвертера, а у анализатора и генератора — только со схемой структуры; обработчик рёбром графа не
бывает (тип в тот же тип), универсальный — тоже. Класс сеанса — наследник синхронного или асинхронного базового
сеанса без смешения; класс внешней среды — только у пулового; пуловый класс обязан быть доступен воркеру по пути.
"""
import inspect
import math

from kernel.lib.names import check_identifier
from kernel.multimodal.effectors import (EXECUTION_BOTH, EXECUTION_IN_PROCESS_ONLY, EXECUTION_POOL_ONLY, EXECUTIONS,
                                         KIND_ANALYZER, KIND_CONVERTER, KIND_DECODER, KIND_ENCODER, KIND_GENERATOR,
                                         KIND_PROCESSOR, NOT_UNIVERSAL, SESSION_BASES, UNIVERSALITIES, Analyzer,
                                         Converter, Effector, Encoder, ExternalClass, Generator)
from kernel.multimodal.errors import EffectorRegistrationError
from kernel.multimodal.session import SESSION_METHODS, AsyncEffectorSession, EffectorSession
from kernel.workers.errors import RemoteCallableError
from kernel.workers.tasks import CallablePath

#: Слово роли извлекателя — обработчика с мультивыходом «контейнер → единицы».
EXTRACTOR = 'extractor'
TOKENS_PREFIX = 'get_'
TOKENS_SUFFIX = '_tokens'
#: Виды, у которых `routable` допустим (анализатор и генератор — со схемой).
ROUTABLE_KINDS = (KIND_ENCODER, KIND_DECODER, KIND_CONVERTER, KIND_ANALYZER, KIND_GENERATOR)


def _refuse(name, text):
    raise EffectorRegistrationError(f'эффектор «{name}»: {text}')


def is_token_analyzer_name(name):
    return name.startswith(TOKENS_PREFIX) and name.endswith(TOKENS_SUFFIX) and len(name) > len(TOKENS_PREFIX + TOKENS_SUFFIX)


def check_effector(effector):
    """Все гейты регистрации; вернуть каноническое имя (casefold)."""
    if not isinstance(effector, Effector) or effector.KIND is None:
        raise EffectorRegistrationError(f'регистрируется паспорт конкретного вида эффектора, получено '
                                        f'{type(effector).__name__}')
    name = check_identifier(effector.name, EffectorRegistrationError, 'имя эффектора')
    if effector.owner is not None or effector.is_alive:
        _refuse(name, 'этот паспорт уже зарегистрирован — у эффектора одна регистрация')
    _check_name(name, effector)
    _check_types(name, effector)
    _check_duration(name, effector)
    _check_execution(name, effector)
    _check_session(name, effector)
    _check_routing(name, effector)
    _check_kind_specific(name, effector)
    return name


def _check_name(name, effector):
    if is_token_analyzer_name(name):
        if effector.KIND != KIND_ANALYZER:
            _refuse(name, f'имя «get_…_tokens» — только у анализатора токенов, а это {effector.KIND}')
        if effector.sync_session_class is None or effector.execution == EXECUTION_POOL_ONLY:
            _refuse(name, 'анализатор токенов — синхронный и исполняется в процессе: его зовут синхронные функции '
                          'токенов менеджера')
        return
    parts = name.split('_')
    if len(parts) < 2 or not all(parts):
        _refuse(name, 'имя по конвенции «вид_тип_операция»: вид существительным, затем тип контента')
    word = parts[0]
    if word == EXTRACTOR:
        if effector.KIND != KIND_PROCESSOR:
            _refuse(name, f'«{EXTRACTOR}_» — имя роли обработчика-извлекателя, а это {effector.KIND}')
    elif word != effector.KIND:
        _refuse(name, f'первое слово имени — вид эффектора из паспорта «{effector.KIND}», получено «{word}»')


def _check_hint_list(name, values, what):
    for value in values:
        if not isinstance(value, str) or not value or not value.isascii() or '/' not in value:
            _refuse(name, f'{what}: подсказка типа — строка ASCII вида «семейство/формат», получено {value!r}')


def _check_types(name, effector):
    _check_hint_list(name, effector.input_types, 'типы входа')
    _check_hint_list(name, effector.output_types, 'типы выхода')
    if not isinstance(effector.universality, str) or effector.universality not in UNIVERSALITIES:
        _refuse(name, f'универсальность входа — одно из {UNIVERSALITIES}, получено {effector.universality!r}')
    kind = effector.KIND
    if kind in (KIND_ENCODER, KIND_DECODER, KIND_PROCESSOR, KIND_ANALYZER) and effector.universality == NOT_UNIVERSAL \
            and not effector.input_types:
        _refuse(name, 'типы входа не объявлены (или эффектор универсальный)')
    if kind in (KIND_ENCODER, KIND_DECODER, KIND_GENERATOR) and not effector.output_types:
        _refuse(name, 'типы выхода не объявлены')
    for flag in ('input_stream', 'output_stream'):
        if not isinstance(getattr(effector, flag), bool):
            _refuse(name, f'{flag} — булево')
    if effector.prose is not None and not isinstance(effector.prose, str):
        _refuse(name, 'контекст прозой — строка или None')


def _check_duration(name, effector):
    value = effector.max_duration
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value < math.inf:
        _refuse(name, f'предел времени max_duration — обязательное конечное число секунд > 0 (худший случай работы '
                      f'эффектора; из пределов звеньев складывается дедлайн цепочки), получено {value!r}')
    timeout = effector.worker_task_timeout
    if timeout is not None and (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
                                or not 0 < timeout < math.inf):
        _refuse(name, f'worker_task_timeout — конечное число секунд > 0 или None, получено {timeout!r}')


def _check_execution(name, effector):
    if effector.execution not in EXECUTIONS:
        _refuse(name, f'способ исполнения — один из {EXECUTIONS}, получено {effector.execution!r}')
    if effector.KIND in (KIND_ENCODER, KIND_DECODER) and effector.execution != EXECUTION_POOL_ONLY:
        _refuse(name, 'кодировщик и декодировщик исполняются только в отдельном процессе — execution=pool_only, '
                      'всегда')


def _check_session(name, effector):
    """Комплекты тел: `session` — любой (синхронный, асинхронный, класс внешней среды); `async_session` — только
    асинхронный и только при синхронном `session` (два асинхронных тела — бессмыслица, второе синхронное — тоже)."""
    _check_session_class(name, effector, effector.session_class, 'сеанс')
    second = effector.async_session_class
    if second is None:
        return
    if effector.sync_session_class is None:
        _refuse(name, 'второй комплект тела (async_session) — только у эффектора с синхронным session: асинхронный '
                      'запуск одним асинхронным телом уже обеспечен')
    _check_session_class(name, effector, second, 'асинхронный сеанс (async_session)')
    if not isinstance(second, ExternalClass) and not issubclass(second, AsyncEffectorSession):
        _refuse(name, 'async_session — асинхронный класс сеанса (наследник AsyncEffectorSession)')


def _check_session_class(name, effector, session, what):
    if isinstance(session, ExternalClass):
        if effector.execution != EXECUTION_POOL_ONLY:
            _refuse(name, 'класс внешней среды исполняется только в воркере — execution=pool_only')
        return
    if not isinstance(session, type) or not issubclass(session, SESSION_BASES):
        _refuse(name, f'{what} — класс-наследник EffectorSession или AsyncEffectorSession (или ExternalClass)')
    if issubclass(session, EffectorSession) and issubclass(session, AsyncEffectorSession):
        _refuse(name, f'{what} наследует и синхронный, и асинхронный базовый класс')
    asynchronous = issubclass(session, AsyncEffectorSession)
    for method in SESSION_METHODS + ('process',):
        body = getattr(session, method, None)
        if body is None:
            continue
        if inspect.iscoroutinefunction(body) != asynchronous:
            _refuse(name, f'смешанный сеанс: метод «{method}» — {"обычный" if asynchronous else "async def"} в '
                          f'{"асинхронном" if asynchronous else "синхронном"} сеансе')
    if effector.execution in (EXECUTION_BOTH, EXECUTION_POOL_ONLY):
        try:
            CallablePath.of(session)
        except RemoteCallableError as error:
            _refuse(name, f'пуловый сеанс должен быть доступен воркеру по пути: {error}')


def _check_routing(name, effector):
    if not isinstance(effector.routable, bool):
        _refuse(name, 'routable — булево')
    if effector.lossy is not None and not isinstance(effector.lossy, bool):
        _refuse(name, 'lossy — булево или None')
    if isinstance(effector.cost, bool) or not isinstance(effector.cost, int) or effector.cost < 0:
        _refuse(name, f'cost — целое ≥ 0, получено {effector.cost!r}')
    if not effector.routable:
        return
    if effector.KIND not in ROUTABLE_KINDS:
        _refuse(name, 'обработчик не бывает ребром маршрута (тип в тот же тип): routable=true — отказ')
    if effector.universality != NOT_UNIVERSAL:
        _refuse(name, 'универсальный эффектор в маршрутах не участвует: routable=true — отказ')
    if effector.lossy is None:
        _refuse(name, 'маршрутизируемый эффектор обязан объявить lossy (теряет ли он информацию)')
    if isinstance(effector, Analyzer) and effector.output_schema is None:
        _refuse(name, 'маршрутизируемый анализатор обязан объявить схему выхода')
    if isinstance(effector, Generator) and effector.input_schema is None:
        _refuse(name, 'маршрутизируемый генератор обязан объявить схему входа')


def _check_kind_specific(name, effector):
    if isinstance(effector, Encoder):
        if not isinstance(effector.lossless_compression, bool) or not isinstance(effector.lossy_compression, bool):
            _refuse(name, 'кодировщик объявляет, поддерживает ли сжатие без потерь и с потерями (оба — булевы)')
    if isinstance(effector, Converter):
        if effector.universality != NOT_UNIVERSAL:
            # Универсальный конвертер (арх 043, v26.142): вход любой по универсальности — пар нет, только типы выхода.
            if effector.pairs:
                _refuse(name, 'универсальный конвертер пар не объявляет — только типы выхода (output_types)')
            if not effector.output_types:
                _refuse(name, 'универсальный конвертер объявляет типы выхода (output_types)')
            return
        if not effector.pairs:
            _refuse(name, 'конвертер объявляет пары «тип входа → тип выхода»')
        if effector.bare_outputs:
            _refuse(name, 'типы выхода без пар (output_types) — только у универсального конвертера; обычный '
                          'объявляет пары «тип входа → тип выхода»')
        sources = [source for source, _ in effector.pairs]
        if effector.routable and len(sources) != len(set(sources)):
            _refuse(name, 'у маршрутизируемого конвертера у входа один выход: несколько выходов у входа — только '
                          'при routable=false (маршрутизатор не говорит звену, какой выход нужен)')
