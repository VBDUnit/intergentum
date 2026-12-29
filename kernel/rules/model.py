# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модель движка: тип утверждения, узел, дерево, контекст проверки (арх 042 §1, §5; записка §2).

Иерархия типов — по протоколу вызова, не по смыслу (смысл — данные регистрации):

    Assertion                    тип: имя, владелец, схема, sync_allowed, описание, прозы
    ├── FunctionAssertion        лист: body(argument, **params[, ctx]) → результат
    │   └── AsyncAssertion       асинхронный вид: + can_run_sync(...) и async-тело полной проверки
    ├── CompositeAssertion       тело — генератор: просит движок проверить вложенные (`yield inner(value)`)
    │   └── NotAssertion         bool.not — цель нормализации [не]; класс движка
    ├── ConstantAssertion        const.true / const.false — класс движка
    └── ErrorAssertion           error.* — при проверке всегда исключение; заглушку ставит парсер

Модуль регистрирует утверждение функциональным API и классов не видит: подкласс выбирает движок по телу.
Все объекты модели неизменяемы: одно дерево проверяется из многих потоков и задач одновременно; состояние
прогона живёт только в одном вызове `check`.
"""
import dataclasses
import datetime
import inspect
import types
from decimal import Decimal

from kernel.atomic import current_handler_name, current_operation_name, in_atomic_operation, in_sync_handler
from kernel.entities.identifiers import AgentActivityId, RoomId, ToolActivityId
from kernel.language import DEFAULT_LANGUAGE, REQUIRED_LANGUAGES, RUSSIAN, pick_text
from kernel.notifications import SEVERITY_WARNING
from kernel.rules import evaluation, reasons
from kernel.rules.errors import (AssertionContextError, AssertionGlobalError, AssertionLimitError,
                                 AssertionRaisedError, AssertionReferenceError, AssertionStubError,
                                 AssertionSyncViolationError, AssertionUnavailableError, AsyncAssertionInSyncCheckError)
from kernel.rules.schema import (NODE, NODE_REF, NODES, ArgumentRef, LiveTemplate, ParameterValueError, convert,
                                 prose_value)

#: Виды id активности (`CheckContext.caller`).
ACTIVITY_ID_KINDS = (AgentActivityId, ToolActivityId, RoomId)
SYNC_KIND = 'sync'
ASYNC_KIND = 'async'
# Языки прозы (концепт 042 «Обязательный метод прозы») и язык по умолчанию (арх 042 §3, §5) — из `kernel.language`,
# одного источника языка системы; `REQUIRED_LANGUAGES` реэкспортируется для движка.

#: Лимиты концепта 042: глубина дерева, узлы дерева и элементы проверяемого списка, аргумент, число.
MAX_DEPTH = 256
MAX_NODES = 1_050_992
MAX_ELEMENTS = 1_050_992
MAX_ARGUMENT_BYTES = 1 << 30
MAX_ARGUMENT_CHARS = 256 * 1024 * 1024
MAX_NUMBER_BYTES = 1024


class _NotProvided:
    __slots__ = ()

    def __repr__(self):
        return 'NOT_PROVIDED'

    def __bool__(self):
        return False


#: «Аргумент не передан вообще» (концепт 042 «Аргумент [не] задан»): отличим от переданного `None`.
NOT_PROVIDED = _NotProvided()


@dataclasses.dataclass(frozen=True, slots=True)
class CheckContext:
    """Контекст проверки (арх 042 §5): глубина причин, предел размера объяснения, время, id вызова, язык."""

    reason_depth: int = -1
    max_reason_bytes: int | None = None
    now: datetime.datetime | None = None
    call_id: object = None
    language: str | None = None                 # `None` — язык системы (`Kernel.language`; приложение 1.10 §7)
    #: Чей вызов проверяется — id активности (решение архитектора 27.10): утверждения `activity.*` («мой предок /
    #: потомок»); кладёт проверяющий (распознаватель — вызвавшую активность).
    caller: object = None
    world: object = None                  # источник исторических фактов на один прогон

    prospective: bool = False             # проверка варианта до запуска: интерактивное решение ещё недоступно

    def __post_init__(self):
        if not isinstance(self.reason_depth, int) or isinstance(self.reason_depth, bool):
            raise TypeError(f'reason_depth — целое, получено {self.reason_depth!r}')
        if self.max_reason_bytes is not None and (not isinstance(self.max_reason_bytes, int) or
                                                  isinstance(self.max_reason_bytes, bool) or self.max_reason_bytes < 1):
            raise ValueError(f'max_reason_bytes — целое ≥ 1 или None, получено {self.max_reason_bytes!r}')
        if self.now is not None and not isinstance(self.now, datetime.datetime):
            raise TypeError(f'now — datetime или None, получено {type(self.now).__name__}')
        if self.language is not None and (not isinstance(self.language, str) or not self.language):
            raise ValueError(f'language — непустая строка-код языка (ru, en, …) или None, получено {self.language!r}')
        if self.caller is not None and not isinstance(self.caller, ACTIVITY_ID_KINDS):
            raise TypeError(f'caller — id активности или None, получено {type(self.caller).__name__}')


@dataclasses.dataclass(frozen=True, slots=True)
class LoadIssue:
    """Находка загрузки: стадия (`structure` / `name` / `parameters`), путь узла, текст, имя типа (если было)."""

    stage: str
    path: tuple
    message: str
    name: str | None = None


def _accepts_ctx(function):
    try:
        return 'ctx' in inspect.signature(function).parameters
    except (TypeError, ValueError):
        return False


def _call(function, wants_ctx, value, params, level):
    if wants_ctx:
        return function(value, ctx=level, **params)
    return function(value, **params)


class Assertion:
    """Зарегистрированный тип утверждения. Неизменяем; живёт в реестре; узлы дерева ссылаются на него."""

    kind = SYNC_KIND
    __slots__ = ('name', 'owner', 'schema', 'sync_allowed', 'description', 'proses', '_missing_language', '_sealed', 'history_safe')

    def __init__(self, name, owner, schema, sync_allowed, description, prose, missing_language=None):
        setter = object.__setattr__
        setter(self, 'name', name)
        setter(self, 'owner', owner)
        setter(self, 'schema', schema)
        setter(self, 'sync_allowed', sync_allowed)
        setter(self, 'description', description)
        setter(self, 'proses', types.MappingProxyType(dict(prose)))      # язык → вызываемое params → фраза
        setter(self, '_missing_language', missing_language)             # (имя, язык) → оповещение, раз на пару
        setter(self, '_sealed', True)
        setter(self, 'history_safe', False)

    def __setattr__(self, name, value):
        raise AttributeError(f'тип утверждения «{self.name}» неизменяем')

    def __delattr__(self, name):
        raise AttributeError(f'тип утверждения «{self.name}» неизменяем')

    @property
    def is_async(self):
        return self.kind == ASYNC_KIND

    @property
    def has_nested(self):
        return self.schema.has_nested

    @property
    def languages(self):
        return tuple(self.proses)

    def prose(self, params, language):
        """Фраза утверждения на языке `language` (вложенные — уже фразами). Язык здесь обязателен: его разрешает
        граница — дерево (`AssertionTree.prose`) или контекст проверки — один раз, через язык системы (второе
        ревью, R-17). Языка нет — предупреждение и откат на английский, а если нет и его — на первый имеющийся
        (арх 042 §3)."""
        function = self.proses.get(language)
        if function is None:
            if self._missing_language is not None:
                self._missing_language(self.name, language)
            function = pick_text(self.proses, language)
        text = function(params)
        return text if isinstance(text, str) else str(text)

    def start(self, value, params, level):
        """Начать проверку узла: результат (лист), генератор (составное) или `AsyncLeaf` (асинхронный вид)."""
        raise NotImplementedError

    def __repr__(self):
        return f'{type(self).__name__}({self.name!r}, owner={self.owner!r})'


class FunctionAssertion(Assertion):
    """Лист: тело — обычная функция, её возврат — результат узла."""

    __slots__ = ('body', '_body_ctx')

    def __init__(self, name, owner, schema, sync_allowed, description, prose, body, missing_language=None):
        super().__init__(name, owner, schema, sync_allowed, description, prose, missing_language)
        object.__setattr__(self, 'body', body)
        object.__setattr__(self, '_body_ctx', _accepts_ctx(body))

    def start(self, value, params, level):
        return _call(self.body, self._body_ctx, value, params, level)


class AsyncAssertion(FunctionAssertion):
    """Асинхронный вид (арх 042 §cb): `can_run_sync` → синхронное тело (готовый вердикт) | async-тело (полная)."""

    kind = ASYNC_KIND
    __slots__ = ('can_run_sync', 'body_async', '_can_ctx', '_async_ctx')

    def __init__(self, name, owner, schema, sync_allowed, description, prose, body, can_run_sync,
                 body_async, missing_language=None):
        super().__init__(name, owner, schema, sync_allowed, description, prose, body, missing_language)
        object.__setattr__(self, 'can_run_sync', can_run_sync)
        object.__setattr__(self, 'body_async', body_async)
        object.__setattr__(self, '_can_ctx', _accepts_ctx(can_run_sync))
        object.__setattr__(self, '_async_ctx', _accepts_ctx(body_async))

    def start(self, value, params, level):
        return evaluation.AsyncLeaf(self, value, params, level)

    def answer_sync(self, value, params, level):
        if _call(self.can_run_sync, self._can_ctx, value, params, level) is not True:
            raise AsyncAssertionInSyncCheckError(
                f'синхронная проверка дерева «{level.tree_name}»: асинхронное утверждение «{self.name}» не может '
                f'ответить мгновенно (can_run_sync — «нет»); проверяй асинхронно (check_async) или замени '
                f'асинхронные узлы константой (kernel_assertion_tree_replace_async_nodes_non_atomic)')
        return _call(self.body, self._body_ctx, value, params, level)

    async def answer_async(self, value, params, level):
        return await _call(self.body_async, self._async_ctx, value, params, level)


class CompositeAssertion(Assertion):
    """Составное: тело — генератор; вложенное проверяет движок по просьбе `yield inner(value)`.

    `awaits=True` — тело может просить данные, которые бывают только асинхронно (`kit.fetch`), поэтому узел
    считается асинхронным (дерево с ним — `has_async_nodes`).
    """

    __slots__ = ('body', '_body_ctx', 'awaits')

    def __init__(self, name, owner, schema, sync_allowed, description, prose, body, awaits=False,
                 missing_language=None):
        super().__init__(name, owner, schema, sync_allowed, description, prose, missing_language)
        object.__setattr__(self, 'body', body)
        object.__setattr__(self, '_body_ctx', _accepts_ctx(body))
        object.__setattr__(self, 'awaits', bool(awaits))

    @property
    def kind(self):
        return ASYNC_KIND if self.awaits else SYNC_KIND

    def start(self, value, params, level):
        return _call(self.body, self._body_ctx, value, params, level)


def _not_body(argument, inner, ctx):
    result = yield inner(argument)
    if result is True:
        if not ctx.wants_reason:
            return False
        return reasons.true_explanation(ctx, inner.prose(ctx.language), argument)
    return True


def _not_prose_ru(params):
    return f'неверно, что {params["inner"]}'


def _not_prose_en(params):
    return f'it is not true that {params["inner"]}'


class NotAssertion(CompositeAssertion):
    """`bool.not` — единственное место отрицания; парсер разворачивает в него `[не]X` и схлопывает двойные."""

    __slots__ = ()

    def __init__(self, name, owner, schema, description):
        super().__init__(name, owner, schema, True, description, {'ru': _not_prose_ru, 'en': _not_prose_en}, _not_body)


class ConstantAssertion(Assertion):
    """`const.true` / `const.false` — константы (в том числе замена асинхронных узлов)."""

    __slots__ = ('value',)

    def __init__(self, name, owner, schema, description, value, prose):
        super().__init__(name, owner, schema, True, description, prose)
        object.__setattr__(self, 'value', bool(value))

    def start(self, value, params, level):
        if self.value:
            return True
        return level.text('всегда ложное утверждение', 'always false assertion') if level.wants_reason else False


class ErrorAssertion(Assertion):
    """`error.*` — при проверке ВСЕГДА исключение (не ложь: `bool.not` над ней не должен дать успех)."""

    __slots__ = ('error_class', 'parameter')

    def __init__(self, name, owner, schema, description, error_class, parameter, prose):
        super().__init__(name, owner, schema, True, description, prose)
        object.__setattr__(self, 'error_class', error_class)
        object.__setattr__(self, 'parameter', parameter)

    def start(self, value, params, level):
        text = params.get(self.parameter, '')
        if self.error_class is AssertionStubError:
            raise AssertionStubError(f'дерево «{level.tree_name}»: утверждение-заглушка — {text}')
        raise AssertionRaisedError(f'дерево «{level.tree_name}»: {text}')


# --- ручки для тел ---

class Nested:
    """Ручка вложенного узла для составного тела: `result = yield inner(value)`; проза — `inner.prose(язык)`."""

    __slots__ = ('node',)

    def __init__(self, node):
        self.node = node

    def __call__(self, value):
        return evaluation.Eval(self.node, value)

    def prose(self, language):
        return self.node.prose(language)

    @property
    def name(self):
        return self.node.assertion.name

    def __repr__(self):
        return f'Nested({self.node.assertion.name!r})'


class NodeView:
    """Невычисляемая ссылка на узел (`assertion_ref`): устройство узла для утверждений об утверждениях."""

    __slots__ = ('node',)

    def __init__(self, node):
        self.node = node

    @property
    def name(self):
        return self.node.assertion.name

    @property
    def owner(self):
        return self.node.assertion.owner

    @property
    def has_nested(self):
        return any(True for _ in self.node.children(include_refs=False))

    def prose(self, language):
        return self.node.prose(language)


def _read_global(level, name):
    try:
        world = level.context.world
        return level.env.read_global(name) if world is None else world.read_global(name)
    except AssertionGlobalError:
        raise
    except LookupError as error:
        raise AssertionGlobalError(f'дерево «{level.tree_name}»: глобальной переменной «{name}» нет '
                                   f'(подстановка {{{{global.{name}}}}} в параметр)') from error


class AssertionNode:
    """Узел дерева: тип + параметры этого вхождения (канонические) + исходная структура у заглушек."""

    __slots__ = ('assertion', 'params', 'raw', 'issue', '_static', '_live')

    def __init__(self, assertion, params, raw=None, issue=None):
        setter = object.__setattr__
        frozen = types.MappingProxyType(dict(params))
        setter(self, 'assertion', assertion)
        setter(self, 'params', frozen)
        setter(self, 'raw', raw)
        setter(self, 'issue', issue)
        live = tuple(name for name, value in frozen.items() if isinstance(value, (LiveTemplate, ArgumentRef)))
        setter(self, '_live', live)
        setter(self, '_static', self._handles(assertion.schema, frozen))

    def __setattr__(self, name, value):
        raise AttributeError('узел дерева неизменяем')

    @staticmethod
    def _handles(schema, params):
        """Параметры для тела, построенные один раз: вложенные — ручки `Nested`, ссылки — `NodeView`."""
        out = {}
        for name, value in params.items():
            parameter = schema.get(name)
            if isinstance(value, AssertionNode):
                out[name] = NodeView(value) if parameter is not None and parameter.kind == NODE_REF else Nested(value)
            elif isinstance(value, tuple) and value and all(isinstance(item, AssertionNode) for item in value):
                out[name] = tuple(Nested(item) for item in value)
            elif parameter is not None and parameter.kind == NODES and value == ():
                out[name] = ()
            else:
                out[name] = value
        return out

    def render_texts(self, level):
        """Тексты параметров для рендерера ядра при полном рендере (`rules_full_render_parameters`): плейсхолдер
        ВНУТРИ текста. Их рендер — просьба данных прогона: попытка в синхронной проверке, асинхронно — в асинхронной."""
        if not self._live or not level.full_render:
            return ()
        return tuple(text for name in self._live if isinstance(self.params[name], LiveTemplate)
                     for text in self.params[name].embedded_texts)

    def resolve(self, level, rendered=None):
        """Параметры для тела: без живых шаблонов — готовый словарь (тело получает его распаковкой `**`, копией);
        с шаблонами — копия со значениями переменных на этот момент; `rendered` — тексты, уже отрендеренные
        рендерером ядра (полный рендер параметров), по исходному тексту."""
        if not self._live:
            return self._static
        out = dict(self._static)
        env = level.env
        for name in self._live:
            value = self.params[name]
            if isinstance(value, ArgumentRef):
                out[name] = self._reference(value, level)
                continue
            render = None
            if level.full_render and value.has_embedded:
                if rendered is None or any(text not in rendered for text in value.embedded_texts):
                    raise AssertionUnavailableError(
                        f'дерево «{level.tree_name}», узел «{self.assertion.name}», параметр «{name}»: полный рендер '
                        f'параметров включён, а отрендеренного текста нет')
                render = rendered.__getitem__
            try:
                out[name] = value.resolve(lambda variable: _read_global(level, variable), render, env.show_templates)
            except ParameterValueError as error:
                raise AssertionGlobalError(f'дерево «{level.tree_name}», узел «{self.assertion.name}», параметр '
                                           f'«{name}» после подстановки {value.raw!r}: {error}') from None
        return out

    def _reference(self, ref, level):
        root = level.root_argument
        where = f'дерево «{level.tree_name}», узел «{self.assertion.name}», ссылка на аргумент «{ref.name}»'
        if not isinstance(root, dict):
            raise AssertionReferenceError(f'{where}: корневой аргумент проверки — не словарь аргументов '
                                          f'({type(root).__name__})')
        if ref.name not in root:
            raise AssertionReferenceError(f'{where}: такого аргумента нет (есть: {", ".join(map(str, root)) or "—"})')
        try:
            return convert(ref.parameter, root[ref.name])
        except ParameterValueError as error:
            raise AssertionReferenceError(f'{where}: значение не годится параметру «{ref.parameter.name}»: {error}') \
                from None

    def children(self, include_refs=True):
        schema = self.assertion.schema
        for name, value in self.params.items():
            parameter = schema.get(name)
            if isinstance(value, AssertionNode):
                if include_refs or parameter is None or parameter.kind != NODE_REF:
                    yield value
            elif isinstance(value, tuple):
                for item in value:
                    if isinstance(item, AssertionNode):
                        yield item

    def prose(self, language):
        schema = self.assertion.schema
        params = {}
        for name, value in self.params.items():
            if isinstance(value, AssertionNode):
                params[name] = value.prose(language)
            elif isinstance(value, tuple) and value and all(isinstance(item, AssertionNode) for item in value):
                # Пустая проза узла законна (ТЗ «Порядок 04.11» §7): такой узел выпадает из склейки составного.
                params[name] = tuple(text for text in (item.prose(language) for item in value) if text)
            elif isinstance(value, ArgumentRef):
                params[name] = f'значение аргумента «{value.name}»' if language == RUSSIAN else f'argument «{value.name}»'
            elif isinstance(value, (LiveTemplate, bytes)):
                params[name] = prose_value(value)
            elif isinstance(value, tuple) and schema.get(name) is not None and schema.get(name).kind == 'bytes_list':
                params[name] = tuple(prose_value(item) for item in value)
            else:
                params[name] = value
        return self.assertion.prose(params, language)

    @property
    def is_stub(self):
        return self.issue is not None

    def __repr__(self):
        return f'AssertionNode({self.assertion.name!r})'


def check_argument_limits(value, where='аргумент'):
    """Лимиты концепта 042 на проверяемое значение; превышение — `AssertionLimitError` (не провал)."""
    if isinstance(value, str):
        if len(value) > MAX_ARGUMENT_CHARS:
            raise AssertionLimitError(f'{where}: строка длиннее {MAX_ARGUMENT_CHARS} символов ({len(value)})')
    elif isinstance(value, (bytes, bytearray, memoryview)):
        if len(value) > MAX_ARGUMENT_BYTES:
            raise AssertionLimitError(f'{where}: байт больше {MAX_ARGUMENT_BYTES} ({len(value)})')
    elif isinstance(value, (list, tuple, dict, set, frozenset)):
        if len(value) > MAX_ELEMENTS:
            raise AssertionLimitError(f'{where}: элементов больше {MAX_ELEMENTS} ({len(value)})')
    elif isinstance(value, int) and not isinstance(value, bool):
        if value.bit_length() > MAX_NUMBER_BYTES * 8:
            raise AssertionLimitError(f'{where}: целое длиннее {MAX_NUMBER_BYTES} байт')
    elif isinstance(value, Decimal):
        if value.is_finite() and len(value.as_tuple().digits) > MAX_NUMBER_BYTES * 2:
            raise AssertionLimitError(f'{where}: десятичное число длиннее {MAX_NUMBER_BYTES} байт')
    return value


class TreeEnvironment:
    """Что дерево берёт у движка: чтение глобальных, предел объяснения по умолчанию, замер и оповещение."""

    __slots__ = ('read_global', 'max_reason_bytes', 'sync_warning', 'clock', 'notify', 'full_render', 'render',
                 'render_async', 'show_templates', 'language', 'multimodal', 'activities')

    def __init__(self, read_global, max_reason_bytes, sync_warning=0.0, clock=None, notify=None, *,
                 full_render=False, render=None, render_async=None, show_templates=True, language=None,
                 multimodal=None, activities=None):
        self.language = language or (lambda: DEFAULT_LANGUAGE)   # язык системы — функция (ядро отдаёт актуальный)
        self.read_global = read_global
        self.max_reason_bytes = max_reason_bytes
        self.sync_warning = sync_warning
        self.clock = clock
        self.notify = notify
        self.full_render = full_render          # плейсхолдеры внутри текста — рендерером ядра (1.12), не склейкой
        self.render = render                    # попытка синхронного рендера текста → текст или None («не получилось»)
        self.render_async = render_async        # async рендер текста → текст
        self.show_templates = show_templates    # в причинах — шаблон параметра, а не подставленное значение
        #: Менеджер мультимодального контента — функция (он стартует позже движка) или None: утверждения пользуются
        #: его эффекторами и функциями токенов через `ctx.multimodal` (ТЗ 1.11г §1 п.29).
        self.multimodal = multimodal
        #: Менеджер активностей — функция или None: утверждения `activity.*` читают родословную через `ctx.activities`.
        self.activities = activities


class AssertionTree:
    """Загруженное дерево: корень + кеши загрузки. Проверка — метод дерева (арх 042 §1)."""

    __slots__ = ('root', 'name', 'issues', 'node_count', 'depth', 'is_sync_allowed', 'has_async_nodes',
                 'not_sync_nodes', 'async_nodes', '_env')

    def __init__(self, root, name, issues, env):
        setter = object.__setattr__
        setter(self, 'root', root)
        setter(self, 'name', name)
        setter(self, 'issues', tuple(issues))
        setter(self, '_env', env)
        count, depth, not_sync, async_nodes = 0, 0, [], []
        stack = [(root, 1, False)]
        while stack:
            node, level, is_ref = stack.pop()
            count += 1
            depth = max(depth, level)
            if not is_ref:
                if not node.assertion.sync_allowed:
                    not_sync.append(node.assertion.name)
                elif env.full_render and any(isinstance(value, LiveTemplate) and value.has_embedded
                                             for value in node.params.values()):
                    not_sync.append(f'{node.assertion.name} (полный рендер параметра)')
                if node.assertion.is_async:
                    async_nodes.append(node.assertion.name)
            schema = node.assertion.schema
            for name, value in node.params.items():
                parameter = schema.get(name)
                child_ref = is_ref or (parameter is not None and parameter.kind == NODE_REF)
                if isinstance(value, AssertionNode):
                    stack.append((value, level + 1, child_ref))
                elif isinstance(value, tuple):
                    stack.extend((item, level + 1, child_ref) for item in value if isinstance(item, AssertionNode))
        setter(self, 'node_count', count)
        setter(self, 'depth', depth)
        setter(self, 'not_sync_nodes', tuple(dict.fromkeys(not_sync)))
        setter(self, 'async_nodes', tuple(dict.fromkeys(async_nodes)))
        setter(self, 'is_sync_allowed', not not_sync)
        setter(self, 'has_async_nodes', bool(async_nodes))

    def __setattr__(self, name, value):
        raise AttributeError('дерево утверждений неизменяемо')

    # --- проверка ---

    def _level(self, context, argument):
        if context is None:
            context = CheckContext()
        elif not isinstance(context, CheckContext):
            raise TypeError(f'контекст проверки — CheckContext, получено {type(context).__name__}')
        if context.language is None:
            context = dataclasses.replace(context, language=self._env.language())
        limit = context.max_reason_bytes or self._env.max_reason_bytes
        level = evaluation.CheckLevel(context.reason_depth, context, evaluation.Budget(limit), self.name, self._env,
                                      argument)
        return level, limit

    def _sync_gate(self):
        if self.is_sync_allowed:
            return
        handler = in_sync_handler()
        operation = in_atomic_operation()
        if not (handler or operation):
            return
        where = []
        if handler:
            where.append(f'синхронного обработчика «{current_handler_name()}»')
        if operation:
            where.append(f'атомарной операции «{current_operation_name()}»')
        raise AssertionSyncViolationError(
            f'дерево «{self.name}» проверяется внутри {" и ".join(where)}, а в нём есть утверждения без '
            f'sync_allowed: {", ".join(self.not_sync_nodes)} (концепт 042 «Синхронная безопасность»; З-10): '
            f'в синхронном контексте — только деревья, у всех узлов которых sync_allowed; остальное — асинхронно')

    def check(self, argument=NOT_PROVIDED, context=None):
        """Синхронная проверка: `True` — пройдено; иное — причина провала; исключение — третий исход."""
        self._sync_gate()
        check_argument_limits(argument)
        level, limit = self._level(context, argument)
        env = self._env
        measured = env.sync_warning > 0 and env.clock is not None and (in_sync_handler() or in_atomic_operation())
        started = env.clock() if measured else None
        result = evaluation.run_sync(self.root, argument, level)
        if measured:
            spent = env.clock() - started
            if spent > env.sync_warning and env.notify is not None:
                env.notify(SEVERITY_WARNING, 'rules.slow_sync_check',
                           f'дерево «{self.name}» проверялось синхронно {spent:.3f} с в синхронном контексте (порог '
                           f'{env.sync_warning} с): возможна ложная декларация sync_allowed у одного из утверждений')
        return reasons.limit_reason(result, limit, level)

    async def check_async(self, argument=NOT_PROVIDED, context=None):
        """Асинхронная проверка: асинхронные узлы — полной проверкой, синхронные — тем же ядром."""
        check_argument_limits(argument)
        level, limit = self._level(context, argument)
        result = await evaluation.run_async(self.root, argument, level)
        return reasons.limit_reason(result, limit, level)

    def can_run_sync(self):
        """Может ли дерево целиком проверяться синхронно без асинхронных мест (нет асинхронных узлов)."""
        return not self.has_async_nodes

    # --- проза и обход ---

    def prose(self, language=None):
        """Проза дерева на языке `language` (`None` — язык системы), рекурсивно по структуре (концепт 042)."""
        return self.root.prose(language or self._env.language())

    @property
    def preview_safe(self):
        """Для подсказок подходят только деревья над готовыми данными, без внешнего действия."""
        return not self.has_async_nodes and not self.issues and all(
            node.assertion.history_safe and not any(isinstance(v, LiveTemplate) for v in node.params.values())
            for node in self.iter_nodes())

    def iter_nodes(self):
        stack = [self.root]
        while stack:
            node = stack.pop()
            yield node
            stack.extend(reversed(tuple(node.children())))

    def __repr__(self):
        return f'AssertionTree({self.name!r}, узлов {self.node_count}, глубина {self.depth})'


def dt_now(level):
    """«Сейчас» из контекста проверки; нет — ошибка времени проверки (не ложь; концепт 042 v26.50)."""
    now = level.now
    if now is None:
        raise AssertionContextError(f'дерево «{level.tree_name}»: утверждению нужно текущее время, а в контексте '
                                    f'проверки его нет — проверяющий обязан положить CheckContext(now=…)')
    return now


#: Виды параметров-узлов (реэкспорт для парсера и набора приёмов).
NODE_KIND, NODES_KIND, NODE_REF_KIND = NODE, NODES, NODE_REF
