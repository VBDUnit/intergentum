# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Прогон дерева: один механизм на синхронную и асинхронную проверку (арх 042 §5, §cb; записка §3).

Составное утверждение пишется генератором и не зовёт вложенное само: отдаёт просьбу `Eval(узел, значение)` и
получает результат обратно. Ядро прогона (`_core`) держит явный стек генераторов — без рекурсии Python, глубина
256 и миллион узлов стеку не угроза — и уменьшает глубину причин на каждой просьбе (принуждение `reason_depth`
по построению). Асинхронные места — `AsyncLeaf` (лист асинхронного вида) и `Fetch` (составному нужны данные,
которые бывают только асинхронно) — ядро отдаёт наружу; синхронный прогонщик отвечает на них мгновенным ответом
или диагностируемой ошибкой, асинхронный — ждёт. Итог узла нормализуется: `is True` → `True`; на нулевой глубине
провал — голое `False`; иначе — причина как есть.

Исключения движок не перехватывает: исключение вложенного бросается в генератор родителя (`throw`) — составное
тело вправе поймать СВОЮ ожидаемую ошибку; не поймало — исключение поднимается дальше, до вызывающего `check`.
"""
import types

from kernel.language import RUSSIAN
from kernel.rules.errors import AssertionUnavailableError, AsyncAssertionInSyncCheckError, HistoricalFactsUnavailable


class _NotReady:
    __slots__ = ()

    def __repr__(self):
        return 'NOT_READY'


#: Ответ синхронной попытки `Fetch`: мгновенно данных нет — нужна асинхронная работа.
NOT_READY = _NotReady()


class Budget:
    """Бюджет размера объяснения на одну проверку (горизонталь; концепт 042 «предельный размер»)."""

    __slots__ = ('limit', 'remaining')

    def __init__(self, limit):
        self.limit = limit
        self.remaining = limit

    def take(self, size):
        """Взять `size` байт; `False` — бюджет исчерпан (причину больше не собирать)."""
        if self.remaining <= 0:
            return False
        self.remaining -= size
        return True

    @property
    def exhausted(self):
        return self.remaining <= 0


class CheckLevel:
    """Уровень прогона — то, что тело утверждения видит как `ctx`: остаток глубины причин, время, язык, id вызова.

    Уровни одной проверки сцеплены: `deeper()` кешируется, поэтому массовое утверждение на миллион элементов не
    аллоцирует миллион контекстов.
    """

    __slots__ = ('reason_depth', 'context', 'budget', 'tree_name', 'env', 'root_argument', '_deeper')

    def __init__(self, reason_depth, context, budget, tree_name, env, root_argument=None):
        self.reason_depth = reason_depth
        self.context = context
        self.budget = budget
        self.tree_name = tree_name
        self.env = env                      # окружение дерева: чтение глобальных, рендер, настройки показа
        self.root_argument = root_argument  # корневой аргумент проверки — для ссылок `{ ref = "имя" }`
        self._deeper = None

    @property
    def multimodal(self):
        """Менеджер мультимодального контента — эффекторы, цепочки, функции токенов (ТЗ 1.11г §1 п.29); его нет в
        ядре — `AssertionUnavailableError`."""
        if self.context.world is not None:
            raise HistoricalFactsUnavailable('мультимодальные службы недоступны при исторической проверке')
        provider = getattr(self.env, 'multimodal', None)
        manager = provider() if provider is not None else None
        if manager is None:
            raise AssertionUnavailableError('менеджера мультимодального контента нет в этом ядре — утверждение, '
                                            'которому он нужен, проверить нечем')
        return manager

    @property
    def activities(self):
        """Менеджер активностей — родословная для утверждений `activity.*` (решение архитектора 27.10); нет —
        `AssertionUnavailableError`."""
        if self.context.world is not None:
            raise HistoricalFactsUnavailable('живой менеджер активностей недоступен при исторической проверке')
        provider = getattr(self.env, 'activities', None)
        manager = provider() if provider is not None else None
        if manager is None:
            raise AssertionUnavailableError('менеджера активностей нет в этом окружении — утверждение о родословной '
                                            'проверить нечем')
        return manager

    def find_activity(self, activity_id):
        world = self.context.world
        return self.activities.kernel_find_activity_atomic(activity_id) if world is None else world.find_activity(activity_id)

    def find_ancestor(self, card):
        world = self.context.world
        if world is not None:
            return world.find_ancestor(card)
        return self.activities.kernel_find_activity_atomic(card.activity_id)

    @property
    def full_render(self):
        world = self.context.world
        return self.env.full_render if world is None else world.full_render

    @property
    def caller(self):
        return self.context.caller

    @property
    def wants_reason(self):
        return self.reason_depth != 0

    @property
    def now(self):
        if self.context.now is None and self.context.world is not None:
            raise HistoricalFactsUnavailable('в позиции отсутствует время')
        return self.context.now

    @property
    def language(self):
        return self.context.language

    @property
    def call_id(self):
        return self.context.call_id

    def deeper(self):
        deeper = self._deeper
        if deeper is None:
            depth = self.reason_depth - 1 if self.reason_depth > 0 else self.reason_depth
            deeper = CheckLevel(depth, self.context, self.budget, self.tree_name, self.env, self.root_argument)
            self._deeper = deeper
        return deeper

    def text(self, ru, en):
        """Фраза на языке проверки (комментарии движка и встроенных в причинах)."""
        return ru if self.context.language == RUSSIAN else en             # прочие языки — английский (арх 042 §5)


class Eval:
    """Просьба составного тела: «проверь узел на значении»."""

    __slots__ = ('node', 'value')

    def __init__(self, node, value):
        self.node = node
        self.value = value


class Fetch:
    """Просьба составного тела: «нужны данные» — синхронная попытка и асинхронное получение."""

    __slots__ = ('sync_attempt', 'fetch_async', 'what')

    def __init__(self, sync_attempt, fetch_async, what):
        self.sync_attempt = sync_attempt        # () → значение или NOT_READY
        self.fetch_async = fetch_async          # async () → значение
        self.what = what                        # что за данные — для диагностики


class AsyncLeaf:
    """Лист асинхронного вида, встреченный прогоном: тип, значение, параметры узла, уровень."""

    __slots__ = ('assertion', 'value', 'params', 'level')

    def __init__(self, assertion, value, params, level):
        self.assertion = assertion
        self.value = value
        self.params = params
        self.level = level


def normalize(result, level):
    if result is True:
        return True
    if level.reason_depth == 0:
        return False
    return result


_FRESH = object()


def _render_fetch(level, node, text):
    """Просьба данных «отрендерь текст параметра»: попытка синхронно (`None` — «не готово») и асинхронный рендер."""
    if level.context.world is not None:
        raise HistoricalFactsUnavailable('полный рендер параметров недоступен при исторической проверке')
    env = level.env
    what = f'рендер параметра {text!r} узла «{node.assertion.name}»'
    if env.render is None or env.render_async is None:
        raise AssertionUnavailableError(f'дерево «{level.tree_name}»: {what} — рендерера текста ядра нет')

    def attempt():
        result = env.render(text)
        return NOT_READY if result is None else result
    return Fetch(attempt, lambda: env.render_async(text), what)


def _core(root, value, level):
    """Ядро прогона: генератор; наружу отдаёт `AsyncLeaf`/`Fetch`, внутрь получает их ответы."""
    stack = []
    pending = (root, value, level)
    result = _FRESH
    error = None
    while True:
        if pending is not None:
            node, item, node_level = pending
            pending = None
            try:
                world = node_level.context.world
                if world is not None:
                    world.check_assertion(node.assertion)
                rendered = None
                texts = node.render_texts(node_level)
                if texts:
                    rendered = {}
                    for text in texts:
                        rendered[text] = yield _render_fetch(node_level, node, text)
                started = node.assertion.start(item, node.resolve(node_level, rendered), node_level)
            except Exception as exc:                     # не перехват: исключение уйдёт родителю / вызывающему
                error = exc
            else:
                if isinstance(started, types.GeneratorType):
                    stack.append((started, node_level))
                    result = _FRESH
                elif isinstance(started, AsyncLeaf):
                    try:
                        result = normalize((yield started), node_level)
                    except Exception as exc:
                        error = exc
                else:
                    result = normalize(started, node_level)
        if not stack:
            if error is not None:
                raise error
            return result
        generator, generator_level = stack[-1]
        try:
            if error is not None:
                failure, error = error, None
                request = generator.throw(failure)
            elif result is _FRESH:
                request = generator.send(None)
            else:
                request = generator.send(result)
        except StopIteration as stop:
            stack.pop()
            result = normalize(stop.value, generator_level)
            continue
        except Exception as exc:
            stack.pop()
            error = exc
            continue
        if isinstance(request, Eval):
            pending = (request.node, request.value, generator_level.deeper())
        elif isinstance(request, Fetch):
            try:
                result = yield request                   # сырые данные, без нормализации
            except Exception as exc:
                error = exc
        else:
            error = TypeError(f'составное утверждение отдало движку {type(request).__name__}: допустимы только '
                              f'просьбы Eval (через ручку вложенного) и Fetch (kit.fetch)')


def run_sync(root, value, level):
    """Синхронный прогон: асинхронные места — только с мгновенным ответом, иначе диагностируемая ошибка."""
    core = _core(root, value, level)
    answer, failure = None, None
    try:
        request = core.send(None)
        while True:
            try:
                if level.context.world is not None:
                    raise HistoricalFactsUnavailable('внешние данные недоступны при исторической проверке')
                if isinstance(request, AsyncLeaf):
                    answer = request.assertion.answer_sync(request.value, request.params, request.level)
                else:
                    answer = request.sync_attempt()
                    if answer is NOT_READY:
                        raise AsyncAssertionInSyncCheckError(
                            f'синхронная проверка дерева «{level.tree_name}»: {request.what} — только асинхронно '
                            f'(данных нет в памяти); проверяй асинхронно (check_async) или замени асинхронные узлы '
                            f'константой (kernel_assertion_tree_replace_async_nodes_non_atomic)')
            except Exception as exc:
                failure = exc
            if failure is not None:
                failure, thrown = None, failure
                request = core.throw(thrown)
            else:
                request = core.send(answer)
    except StopIteration as stop:
        return stop.value


async def run_async(root, value, level):
    """Асинхронный прогон: асинхронные листья и данные — полной асинхронной работой; синхронные узлы — тем же ядром."""
    core = _core(root, value, level)
    try:
        request = core.send(None)
        while True:
            failure = None
            answer = None
            try:
                if level.context.world is not None:
                    raise HistoricalFactsUnavailable('внешние данные недоступны при исторической проверке')
                if isinstance(request, AsyncLeaf):
                    answer = await request.assertion.answer_async(request.value, request.params, request.level)
                else:
                    answer = await request.fetch_async()
            except Exception as exc:
                failure = exc
            request = core.throw(failure) if failure is not None else core.send(answer)
    except StopIteration as stop:
        return stop.value
