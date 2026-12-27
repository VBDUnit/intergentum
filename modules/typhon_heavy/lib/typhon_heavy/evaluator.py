# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
Интерпретатор (слой 5): обходит дерево разбора (слой 4) и выполняет программу.

Несущие правила, одинаковые для всех узлов:
  - Значения трогаются ТОЛЬКО через модуль операций (слой 2) — в этом файле нет ни одного
    оператора Python над значениями языка. Это граница безопасности.
  - На каждом узле списывается стресс: линейный (за узел) плюс экспонента по живой глубине
    обхода (`depth_cost`) — та же единственная «крутилка глубины», что у парсера и у
    вложенности значений. Глубина растёт при спуске в подвыражение и падает при возврате,
    поэтому глубокая вложенность исчерпывает серотонин задолго до стены стека Python.
  - Узел, обход которого ещё не реализован, даёт чистую ошибку Typhon, а не сбой Python.

Результат прогона — значение последней инструкции верхнего уровня, если она выражение, иначе
«ничего». Точки входа: `evaluate(serotonin, дерево)` и `run_source(serotonin, исходник)`.
"""

from .lang import ast_nodes as ast
from .lang import tokenize, parse
from .serotonin import Serotonin
from .values import DANGER_ops as ops
from .values.DANGER_argbind import _АРГУМЕНТЫ_БИТ
from .values import DANGER_render as render
from .values import DANGER_convert as convert
from . import output_stream as _вывод_модуль
from .values import DANGER_registry as _registry
from . import milieu as _milieu
from .values import DANGER_factory as _factory
from .errors import TyphonError, ErrorKind
from .config import ITERATION_BITS, depth_cost
from . import builtins
from .values import DANGER_exceptions as exceptions


# Двуместная операция: строка из дерева → функция модуля операций.
_BINOPS = {
    "@": ops.matmul,
    "+": ops.add, "-": ops.sub, "*": ops.mul,
    "/": ops.truediv, "//": ops.floordiv, "%": ops.mod, "**": ops.power,
    "<<": ops.lshift, ">>": ops.rshift,
    "&": ops.bit_and, "|": ops.bit_or, "^": ops.bit_xor,
}


# Внутренние сигналы управления циклом (НЕ ошибки Typhon): их ловят циклы while/for.
class _Break(Exception):
    pass


class _Continue(Exception):
    pass


# Сигнал завершения программы (exit/quit): циклами НЕ ловится, доходит до run, который отдаёт его
# значение как результат прогона. Это же закрывает идею «return на верхнем уровне».
class _Exit(Exception):
    def __init__(self, value):
        self.value = value


class _Возврат(Exception):
    """`return` изнутри тела. Исключением, а не флагом: `return` бывает в глубине вложенных
    циклов и условий, и протаскивать флаг через все ветки значило бы менять каждую."""

    __slots__ = ("значение",)

    def __init__(self, значение):
        Exception.__init__(self)
        self.значение = значение


# Цена объявления подпрограммы. Лексер и парсер остро реагируют на `def`: это не одна
# инструкция, а целый блок, который надо разобрать и удержать. Порядок ста единиц — по ТЗ.
ЦЕНА_ОБЪЯВЛЕНИЯ = 100

# Виды ошибок, которым исполнитель инструкции НЕ ставит номер строки (см. `Evaluator._exec`).
_БЕЗ_СТРОКИ = frozenset((ErrorKind.BURNOUT, ErrorKind.INTERNAL))

# Модули, имя которых язык разрешает сам, без `import` (`os` — при файлах скрипта).
_ВСТРОЕННЫЕ_МОДУЛИ = frozenset(("math", "tre", "os"))


def _присваиваемые_имена(serotonin, тело):
    """Имена, которым присваивает тело функции, включая вложенные циклы и условия.

    Обход по дереву, а не по верхнему уровню: `if ...: n = 1` тоже делает `n` локальной, и
    пропустив это, мы дали бы рецепт не там, где надо, — или не дали бы вовсе.
    """
    serotonin.stress(1)
    найденные = set()

    def remember(name):
        serotonin.stress(1)
        serotonin.stress(len(name))
        найденные.add(name)

    def обойти(узлы, level=0):
        serotonin.stress(depth_cost(level))
        serotonin.stress(len(узлы))
        for узел in узлы:
            serotonin.stress(1)
            if isinstance(узел, ast.Assign):
                for цель in узел.targets:
                    if isinstance(цель, ast.Name):
                        remember(цель.id)
            elif isinstance(узел, ast.AugAssign):
                if isinstance(узел.target, ast.Name):
                    remember(узел.target.id)
            elif isinstance(узел, ast.Delete):
                # `del x` в теле делает `x` локальной — как в Python: чтение после удаления —
                # «referenced before assignment», а не тихое чтение внешней.
                serotonin.stress(len(узел.targets))
                цели = list(узел.targets)
                while цели:
                    serotonin.stress(1)
                    цель = цели.pop()
                    if isinstance(цель, ast.Name):
                        remember(цель.id)
                    elif isinstance(цель, (ast.Tuple, ast.List)):
                        serotonin.stress(len(цель.elts))
                        цели.extend(цель.elts)
            elif isinstance(узел, ast.For):
                if isinstance(узел.target, ast.Name):
                    remember(узел.target.id)
                обойти(узел.body, level + 1)
                if узел.orelse:
                    обойти(узел.orelse, level + 1)
            elif isinstance(узел, ast.While):
                обойти(узел.body, level + 1)
                if узел.orelse:
                    обойти(узел.orelse, level + 1)
            elif isinstance(узел, ast.If):
                обойти(узел.body, level + 1)
                обойти(узел.orelse or (), level + 1)
            elif isinstance(узел, ast.Try):
                обойти(узел.body, level + 1)
                обойти(узел.orelse, level + 1)
                обойти(узел.finalbody, level + 1)
                for handler in узел.handlers:
                    if handler.target is not None:
                        remember(handler.target.id)
                    обойти(handler.body, level + 1)
            elif isinstance(узел, ast.With):
                # `with f() as x:` внутри функции делает `x` локальной — как в Python.
                for элемент in узел.items:
                    if элемент.target is not None:
                        remember(элемент.target.id)
                обойти(узел.body, level + 1)
    обойти(тело)
    serotonin.stress(len(найденные))
    return frozenset(найденные)


# Имена типов, которые пишут по питоновской привычке без кавычек. Для них отказ даёт рецепт.
# Имена типов, похожие на питоновский литерал: почти всегда имеют в виду значение, а не тип.
_ЗНАЧЕНИЕ_ВМЕСТО_ТИПА = {
    "none": "the empty value itself is written `None` (capital N)",
    # ⚠ «(capital D)» — не украшение, а суть рецепта.
    #
    # Без него пример `Decimal("1.5")` показывает регистр, но не НАЗЫВАЕТ его, и модель может
    # не заметить — ровно та беда, ради которой правка и делалась: строчное имя типа против
    # имени с большой буквы.
    #
    # Расхождение с соседним деревом нашлось их сверкой: там уточнение дописали по аналогии с
    # `(capital N)` у `none`, а я не заметил. Это было упущение, не решение.
    "decimal": 'an exact decimal number is written `Decimal("1.5")` (capital D)',
}

# Литералы из других языков и из питоновского в неверном регистре. Замена — то, как это
# пишется здесь.
#
# ⚠ Ключ у них СВОЙ (`literal-case`), а не `type-as-value`: `true` не имя типа, и рецепт
# другой — «пиши с большой буквы», а не «передавай строкой». Хост собирает по ключу памятку,
# и смешав их, показал бы агенту неверный совет.
_ЧУЖИЕ_ЛИТЕРАЛЫ = {
    "true": "True",
    "false": "False",
    "null": "None",
    "nil": "None",
    "undefined": "None",
}

# ⚠ Список имён типов берётся ИЗ ЕДИНОГО ИСТОЧНИКА — `_public_type`, той самой функции, что
# отвечает на `type(x)`. Не переписывается руками.
#
# Соседи собрали свой по встройкам-преобразованиям, и `none` с `decimal` в него не попали:
# они возвращаются `type()`, но встройками не являются. Два разных источника имён, взят один.
#
# У меня список был полон, но написан руками — то есть следующее имя типа попало бы в ту же
# щель. Привязка это закрывает: перебор нашёл ещё четыре имени (`Match`, `Pattern`, `math`,
# `tre`), которых я не вписал.
def _имена_типов():
    from .builtins import имена_типов
    return имена_типов()


_ИМЕНА_ТИПОВ = _имена_типов()


# Приписка берётся из парсера: она общая для всех отказов, и второй экземпляр разъехался бы.
from .lang.parser import ПРИПИСКА as _ПРИПИСКА


# С какой глубины отказ о выгорании называет её.
#
# Глубже восьми уровней вложенности почти наверняка рекурсия. Ниже порога упоминание глубины сбивало бы: на
# плоском цикле она ни при чём.
ПОРОГ_ГЛУБИНЫ_В_ОТКАЗЕ = 8


# Имена встроенных Python — из САМОГО Python, а не списком руками: не устареет и не пропустит.
import builtins as _питон_встроенные
_ВСТРОЕННЫЕ_PYTHON = frozenset(и for и in dir(_питон_встроенные) if not и.startswith("_"))


def _имя_не_найдено(имя, позиция):
    """Отказ на имя, которого нет в языке: либо опечатка, либо запрещённая встройка Python.

    Одна точка на оба места (обращение к имени и вызов по имени) — чтобы они не разошлись.

    ⚠ Встроенное имя Python (`next`, `vars`, `open`, `ExceptionGroup`) → `X is blocked here`
    с общей припиской — тем же словом, что у `lambda` и `import`: одна семья отказов, одно
    правило «разрешено то, что перечислено».

    Иное имя → дословный питоновский `name 'x' is not defined`: это обычная опечатка, и
    отвечать на неё надо как Python.

    Решение архитектора: на встроенное имя ответ — «запрещено», а не «у нас этого нет» и не
    «не поддерживается». Прежнее решение «не определено» этим отменено.
    """
    if имя in _ВСТРОЕННЫЕ_PYTHON:
        raise TyphonError(
            ErrorKind.PYTHON_MISMATCH,
            "`%s` is blocked here. %s" % (имя, _ПРИПИСКА), позиция, mismatch="blocked-builtin")
    raise TyphonError(ErrorKind.NAME, "name %r is not defined" % имя, позиция, guest_type="NameError")


class Evaluator:
    def __init__(self, serotonin, names=None, input_names=None, registry=None,
                 type_registry=None, milieu=None, allowed_types=None):
        self.serotonin = serotonin
        self.names = names if names is not None else {}   # пространство имён: имя → значение
                                                          # (входы 5.7 кладутся сюда заранее)
        # Аудит доступа: счётчик чтений ИМЕНИ каждой входной переменной. Все входы заведены на 0,
        # поэтому непрочитанный вход видно в результате как 0. Считаются обращения к имени (см. _name);
        # это не глубина использования данных, а факт обращения. 0 == к данным не прикасались.
        self.input_reads = {n: 0 for n in (input_names or ())}
        self.depth = 0           # живая глубина обхода (для экспоненты стресса)
        self._вложенный_код = 0  # глубина `exec`/`eval`: их строки не ставят ошибке позицию
        self._функции_вложенного_кода = set()   # объявленные в `exec`: их тело — тоже не строки скрипта
        self._id_map = {}        # пер-прогонная карта для id(): тождество объекта → стабильный номер
        self._id_next = 1
        # Реестр экземпляров: скрытая таблица «номер → живой объект», ОДНА НА ПРОГОН.
        # Из языка недостижим — у скрипта нет доступа к эвалюатору, нет `import` и нет имени,
        # по которому сюда можно обратиться. Сносится в `finally` (см. __run_internal): иначе
        # живые объекты дожили бы до чужого кода в переиспользуемом воркере.
        #
        # ⚠ Номер реестра и номер из `id()` — РАЗНЫЕ ЧИСЛА, и это намеренно. `_id_map` выше даёт
        # виртуальный номер значения для `id()`, реестр — номер живого объекта. Смешивать их
        # нельзя: первый существует для любых значений языка, второй только для хэндлов.
        self.registry = registry if registry is not None else _registry.InstanceRegistry()
        # Реестр ТИПОВ — другое время жизни: он конфигурация процесса, а не состояние
        # прогона. Регистрируется хостом ДО запуска и переживает прогон, поэтому по
        # умолчанию берётся процессно-глобальный.
        if type_registry is None:
            from .api import _TYPE_REGISTRY as _типы
            type_registry = _типы
        self.type_registry = type_registry
        # ⚠ ВИДИМОСТЬ ТИПОВ НА ПРОГОН: множество имён типов из пакетов, объявленных ЭТОЙ
        # задачей. Живёт ровно прогон — как реестр экземпляров, и по той же причине.
        #
        # `None` — ограничения нет (внутрипроцессный путь, старые вызовы). ПУСТОЕ множество —
        # объявлено ничего, и тогда не видно НИЧЕГО. Разница существенная, и молча свести
        # пустое к None значило бы открыть всё тому, кто не объявил ни одного пакета.
        #
        # Зачем вообще: реестр типов не сбрасывается между задачами (типы — конфигурация
        # процесса), и фасад, загруженный вчерашней задачей, для сегодняшней остаётся
        # зарегистрированным. Без этого множества воркер сходится к «видно всё, что
        # когда-либо запрашивали».
        # ⚠ Кладём на РЕЕСТР ЭКЗЕМПЛЯРОВ, а не держим отдельным полем: он уже передаётся во
        # все точки границы и живёт ровно прогон. Отдельный параметр пришлось бы тащить через
        # шесть сигнатур, и забытая ветка означала бы дыру.
        if allowed_types is not None:
            self.registry.allowed_types = allowed_types
        # ⚠ Таблица функций ОДНА на прогон, заполняется ДО исполнения (см. `run`).
        #
        # Почему до: скрипт вида «вызов, ниже объявление» обязан работать — имя разрешается
        # не в момент, когда строка `def` выполнилась. Это снимает класс ошибок «объявил
        # внизу, позвал вверху», а модели так писать естественно.
        #
        # Почему одна: функции только нулевого уровня, вложенных не бывает. Поэтому и
        # `exec("def f(): ...")` изнутри функции кладёт `f` сюда же.
        self.functions = {}
        self._active_exceptions = []
        self._function_defaults = {}  # только текущий прогон, не изменяем AST
        # Кадр вызова: словарь локальных имён либо None на верхнем уровне. Стека не заводим —
        # хватает текущего кадра: при вызове прежний держится в локальной переменной и
        # восстанавливается в `finally`.
        self._frame = None
        # Имена, объявленные `global` в текущем кадре.
        self._globals = None
        # Имена, которым тело текущей функции присваивает. Считаются один раз при входе.
        self._присваиваемые = frozenset()
        # ⚠ Вывод скрипта: и ТЕЧЁТ по ходу, и КОПИТСЯ для результата.
        #
        # Течёт — ради того, зачем print и заведён: увидеть, что скрипт жив, пока он работает.
        # Копится — чтобы вывод получил и тот, кто просто дождался конца, не читая поток.
        #
        # Отдаётся ПРИ ЛЮБОМ исходе, включая сбой: печать до точки падения показывает, где
        # сломалось, и именно тогда она нужнее всего.
        self.output = []
        self._output_bytes = 0
        # Потолок суммарного объёма вывода. `-1` — без ограничения, как в ядре ФС.
        self.предел_вывода = _вывод_модуль.БЕЗ_ПРЕДЕЛА
        # Куда лить по ходу. Ставит воркер; None — только копим (внутрипроцессный прогон).
        self.output_sink = None
        # Файлы скрипта (флаг `script_files`): `DANGER_files.ФайлыПрогона` или None. Ставит
        # `__run_internal`; None — `open` и `os` у скрипта не существуют.
        self.script_fs = None
        # Optional ordered output supplied by the host for this run only.
        self.output_parts = None
        # Прозвища `import` (`from math import sqrt`, `import math as m`): имя → (модуль, член
        # или None). Живут прогон, наружу не уезжают.
        self._прозвища = {}
        # ⚠ 0.11.1: строки «note: import is not needed here» больше нет. Модель написала
        # правильный `import` — заметка её сбивала.
        # Объекты, созданные хозяином на прогон, по имени типа (для модулей фасадов).
        self._созданные_объекты = {}
        # Флаг запуска `allow_del` (0.10.0). Ставит `__run_internal`; здесь — выключен, как у
        # разбора: вызывающий, забывший флаг, получает прежнее поведение. Нужен и `exec`/`eval`.
        self.allow_del = False
        # Milieu — контекст, который получает каждый фасад: серотонин прогона и кортизол.
        # ТОТ ЖЕ объект для всех фасадов, иначе общий предел перестанет быть общим.
        self.milieu = milieu if milieu is not None else _milieu.Milieu(serotonin)
        self._handlers = {
            ast.Num: self._num, ast.Str: self._str, ast.Bytes: self._bytes, ast.Const: self._const,
            ast.Name: self._name,
            ast.BinOp: self._binop, ast.UnaryOp: self._unaryop,
            ast.BoolOp: self._boolop, ast.Compare: self._compare,
            ast.IfExp: self._ifexp, ast.NamedExpr: self._namedexpr,
            ast.List: self._list, ast.Tuple: self._tuple, ast.Dict: self._dict,
            ast.Subscript: self._subscript, ast.Attribute: self._attribute,
            ast.Call: self._call,
            ast.ListComp: self._listcomp, ast.DictComp: self._dictcomp,
            ast.Set: self._set, ast.SetComp: self._setcomp,
            ast.FString: self._fstring,
        }
        self._stmt_handlers = {
            ast.ExprStmt: self._exec_expr,
            ast.FuncDef: self._exec_funcdef, ast.Return: self._exec_return,
            ast.Global: self._exec_global,
            ast.Assign: self._exec_assign, ast.AugAssign: self._exec_augassign,
            ast.If: self._exec_if, ast.While: self._exec_while, ast.For: self._exec_for,
            ast.Break: self._exec_break, ast.Continue: self._exec_continue, ast.Pass: self._exec_pass,
            ast.With: self._exec_with,
            ast.Try: self._exec_try, ast.Raise: self._exec_raise, ast.Assert: self._exec_assert,
            ast.Import: self._exec_import, ast.ImportFrom: self._exec_import_from,
            ast.Delete: self._exec_delete,
        }

    # ───────── вход ─────────

    def run(self, module):
        """Выполнить модуль. Результат — значение последней инструкции верхнего уровня, если
        она выражение; иначе «ничего» (None)."""
        # ⚠ Функции собираются ДО исполнения — отложенное разрешение имён.
        self._собрать_функции(module.body)
        result = None
        try:
            for stmt in module.body:
                value = self._exec(stmt)
                result = value if isinstance(stmt, ast.ExprStmt) else None
        except _Exit as e:
            return e.value                       # exit(value) — досрочный результат
        except (_Break, _Continue):
            raise TyphonError(ErrorKind.SYNTAX, "'break' or 'continue' outside loop", None)
        return result

    # ───────── выполнение инструкций (5.4) ─────────

    def _exec(self, stmt, iteration=0):
        # стресс и глубина — как у выражений (одна общая «крутилка»). Тело цикла каждый проход
        # выполняется на одной и той же глубине, повторные проходы оплачиваются отдельно от глубины.
        self.serotonin.check_running()
        self.depth += 1
        try:
            # Два страха — два списания, складывать нельзя.
            # Гейт по величине не нужен: `self.depth` — счётчик рекурсии САМОГО
            # интерпретатора, задан кодом, а не входом; длинным числом стать не может
            # (раньше кончатся и стек, и серотонин).
            self.serotonin.stress_magnitude(iteration, ITERATION_BITS)  # floor for a single visit
            # ⚠ ВЫГОРАНИЕ ЗДЕСЬ называет ГЛУБИНУ, а не только «серотонин исчерпан».
            #
            # Испытатель: «ошибка указывает на ОБЪЁМ РАБОТЫ, тогда как причина — ГЛУБИНА.
            # Агент пойдёт оптимизировать циклы рисования». Оптимизировать там нечего.
            #
            # Ловится в МОМЕНТ списания, а не в `run`: к возврату наверх глубина уже
            # раскручена до нуля, и назвать её нечем. Первая версия правки это упустила и не
            # сработала — поймано замером.
            #
            # ⚠ Только когда глубина ЗАМЕТНАЯ (порог 8). На плоском цикле упоминание глубины
            # собьёт так же, как сейчас сбивает её отсутствие.
            try:
                self.serotonin.stress(depth_cost(self.depth))   # экспонента по глубине
            except TyphonError as выгорание:
                if (выгорание.kind == ErrorKind.BURNOUT
                        and self.depth >= ПОРОГ_ГЛУБИНЫ_В_ОТКАЗЕ):
                    raise TyphonError(
                        ErrorKind.BURNOUT,
                        # ⚠ ТЕКСТ ЗАМЕНЯЕТСЯ ЦЕЛИКОМ, а не дописывается к базовому.
                        #
                        # Прочитал склейку глазами (пункт 3 приёмки) и увидел противоречие:
                        #
                        #   базовый:    «Reduce the amount of data or the number of steps»
                        #   надстройка: «reduce the depth rather than the amount of work»
                        #
                        # Сначала «уменьши объём», сразу следом «не объём, а глубину». Модель
                        # получает два взаимоисключающих совета в одном предложении и,
                        # скорее всего, послушает первый — то есть пойдёт оптимизировать
                        # циклы, ровно как в задании про отказы, уводящие не туда.
                        #
                        # Когда причина в глубине, совет про объём не просто лишний — он
                        # ВРЕДЕН. Поэтому здесь своё сообщение, а не приписка к чужому.
                        #
                        # По-английски, как и базовое.
                        "Analysis of the run reports: nesting depth %d was reached. Each level of "
                        "nesting makes the work grow quickly, so this is depth, not volume. "
                        # 0.11.1: глубину дают не только рекурсия, но и
                        # циклы в функциях, вызванных из циклов, — у агента рекурсии не было,
                        # а совет говорил только о ней.
                        "Every block, call and nested expression adds a level: a loop inside "
                        "a function called from a loop is already deep; reduce the depth — "
                        "flatten nested loops and calls, and replace recursion with a loop "
                        "and an explicit stack" % self.depth, выгорание.position)
                raise
            handler = self._stmt_handlers.get(type(stmt))
            if handler is None:
                raise TyphonError(ErrorKind.INTERNAL,
                                  "internal error: unexpected statement %s" % type(stmt).__name__, stmt.pos)
            try:
                return handler(stmt)
            except TyphonError as ошибка:
                # ⚠ Номер строки ставится здесь, а не в слое значений: только исполнитель
                # знает, какая инструкция шла. Самая внутренняя ставит первой.
                #
                # Без строки остаются: выгорание — оно про работу всего прогона, а строка,
                # на которой кончился запас, случайна и уведёт искать не там; внутренняя
                # ошибка — она про библиотеку, не про скрипт; и код из `exec`/`eval` —
                # его строки считаются от начала строки-аргумента, и «line 1:» указал бы не
                # туда. Такую ошибку пометит строка скрипта, вызвавшая `exec`.
                if (ошибка.kind not in _БЕЗ_СТРОКИ and stmt.pos is not None
                        and not self._вложенный_код):
                    ошибка.приписать_позицию(stmt.pos)
                if ошибка.guest_type is None:
                    self.serotonin.mark_terminal(ошибка)
                raise
        finally:
            self.depth -= 1

    def _exec_block(self, body, iteration=0):
        for stmt in body:
            self._exec(stmt, iteration)

    def _exec_expr(self, stmt):
        return self.eval_node(stmt.value)

    def _ordinary(self, error):
        # Только явная классификация источника открывает путь к гостевому коду.
        if error.guest_type is None:
            self.serotonin.mark_terminal(error)
            raise error
        self.serotonin.check_running()
        self.serotonin.stress(1)
        return error

    def _exception_value(self, error):
        self.serotonin.stress(1)
        if error.guest_value is None:
            error.guest_value = exceptions.from_error(self.serotonin, error)
        return error.guest_value

    def _exec_try(self, stmt):
        self.serotonin.stress(1)
        pending = None
        try:
            try:
                self._exec_block(stmt.body)
            except TyphonError as error:
                self._ordinary(error)
                self.serotonin.stress(1)
                self._active_exceptions.append(error)
                try:
                    for handler in stmt.handlers:
                        self.serotonin.stress(1)
                        if handler.type is not None:
                            spec = self.eval_node(handler.type)
                            if not exceptions.matches(self.serotonin, self._exception_value(error), spec):
                                continue
                        if handler.target is not None:
                            self._assign_to(handler.target, self._exception_value(error))
                        try:
                            self._exec_block(handler.body)
                        finally:
                            # Служебная очистка привязки, даже при окончательном останове.
                            if handler.target is not None:
                                scope = (self._frame if self._frame is not None
                                         and handler.target.id not in self._globals else self.names)
                                scope.pop(handler.target.id, None)
                        break
                    else:
                        raise
                finally:
                    self._active_exceptions.pop()
            else:
                self._exec_block(stmt.orelse)
        except TyphonError as error:
            pending = self._ordinary(error)
        except (_Break, _Continue, _Exit, _Возврат) as control:
            pending = control
        # Хостовые исключения и немаркированные отказы сюда НЕ проходят.
        self.serotonin.check_running()
        active = isinstance(pending, TyphonError)
        if active:
            self.serotonin.stress(1)
            self._active_exceptions.append(pending)
        try:
            self._exec_block(stmt.finalbody)
        finally:
            if active:
                self._active_exceptions.pop()
        if pending is not None:
            raise pending

    def _exec_raise(self, stmt):
        self.serotonin.stress(1)
        if stmt.value is None:
            if not self._active_exceptions:
                raise TyphonError(ErrorKind.VALUE, "No active exception to reraise",
                                  guest_type="RuntimeError")
            # Один транспорт при повторном raise не копит хостовые кадры.
            raise self._active_exceptions[-1].with_traceback(None)
        value = exceptions.normalize(self.serotonin, self.eval_node(stmt.value))
        if stmt.cause is not None:
            cause = self.eval_node(stmt.cause)
            value._cause = (None if cause is None else exceptions.normalize(self.serotonin, cause))
        raise exceptions.to_error(self.serotonin, value)

    def _exec_assert(self, stmt):
        self.serotonin.stress(1)
        if not ops.truthiness(self.serotonin, self.eval_node(stmt.test), self.registry):
            args = () if stmt.message is None else (self.eval_node(stmt.message),)
            value = exceptions.create(self.serotonin, exceptions.type_by_name("AssertionError"), args)
            raise exceptions.to_error(self.serotonin, value)

    def _exec_pass(self, stmt):
        return None

    def _exec_break(self, stmt):
        raise _Break()

    def _exec_continue(self, stmt):
        raise _Continue()

    def _exec_if(self, stmt):
        if ops.truthiness(self.serotonin, self.eval_node(stmt.test), self.registry):
            self._exec_block(stmt.body)
        else:
            self._exec_block(stmt.orelse)         # elif — это вложенный If внутри orelse
        return None

    def _exec_while(self, stmt):
        iteration = 0
        while ops.truthiness(self.serotonin, self.eval_node(stmt.test), self.registry):
            iteration += 1
            try:
                self._exec_block(stmt.body, iteration)
            except _Break:
                break
            except _Continue:
                continue
        else:
            self._exec_block(stmt.orelse)
        return None

    def _exec_for(self, stmt):
        items = ops.iter_stream(self.serotonin, self.eval_node(stmt.iter))  # поток: жадные — снимок, ленивые — поэлементно
        for iteration, item in enumerate(items, 1):
            self._assign_to(stmt.target, item)    # цель — имя или кортеж (распаковка)
            try:
                self._exec_block(stmt.body, iteration)
            except _Break:
                break
            except _Continue:
                continue
        else:
            self._exec_block(stmt.orelse)
        return None

    def _exec_assign(self, stmt):
        value = self.eval_node(stmt.value)
        for target in stmt.targets:               # a = b = value
            self._assign_to(target, value)
        return None

    def _exec_augassign(self, stmt):
        target = stmt.target
        if isinstance(target, ast.Name):           # цель вычисляется ОДИН раз
            cur = self._name(target)
            # ⚠ 0.10.0: запись — тем же путём, что у присваивания (кадр функции или `global`).
            # Было `self.names[...] = ...`: `x += 1` внутри функции писал во ВНЕШНЮЮ
            # переменную, а локальная оставалась прежней — `def f(): x = 1; x += 1; return x`
            # возвращала 1 и портила глобальный `x`.
            self._assign_to(target, self._augmented_value(stmt, cur))
            return None
        if isinstance(target, ast.Subscript):
            container = self.eval_node(target.value)
            if isinstance(target.index, ast.Slice):
                bounds = self._границы_среза(target.index)
                cur = ops.get_slice(self.serotonin, container, *bounds)
                updated = self._augmented_value(stmt, cur)
                ops.set_slice(self.serotonin, container, *bounds, updated)
                return None
            key = self._ключ_индекса(container, target.index)
            cur = ops.get_item(self.serotonin, container, key)
            ops.set_item(self.serotonin, container, key, self._augmented_value(stmt, cur))
            return None
        if isinstance(target, ast.Attribute):
            obj = self.eval_node(target.value)                  # объект вычисляется ОДИН раз
            getter = ops.resolve_member_read(self.serotonin, obj, target.attr,
                                                self.registry, self.type_registry)   # нужен и читаемый,
            cur = getter(self.serotonin)
            updated = self._augmented_value(stmt, cur)
            setter = ops.resolve_member_write(self.serotonin, obj, target.attr,
                                                 self.registry, self.type_registry)  # и записываемый
            setter(self.serotonin, updated)
            return None
        raise TyphonError(ErrorKind.SYNTAX, "illegal target for augmented assignment", target.pos)

    def _augmented_value(self, stmt, cur):
        # The target has already been resolved and read. Evaluate the RHS exactly once.
        self.serotonin.stress(1)
        value = self.eval_node(stmt.value)
        base = stmt.op[:-1]
        if base == "|":
            return ops.in_place_or(self.serotonin, cur, value)
        # выбор по СТРОКЕ оператора, не по типу значения; список-vs-нет решается внутри ops
        if type(cur) is ops._ХЭНДЛ or type(value) is ops._ХЭНДЛ:
            # Объект пакета: `a += b` — это `a = a + b` через протокол (0.10.0), как у чисел.
            return ops.binary(self.serotonin, base, cur, value)
        if base == "+":
            return ops.in_place_add(self.serotonin, cur, value)
        if base == "*":
            return ops.in_place_mul(self.serotonin, cur, value)
        func = _BINOPS.get(base)
        if func is None:
            raise TyphonError(ErrorKind.INTERNAL, "internal error: unknown augmented operator %r" % base, None)
        return func(self.serotonin, cur, value)

    def _assign_to(self, target, value):
        if isinstance(target, ast.Name):
            # ⚠ Внутри функции присваивание создаёт ЛОКАЛЬНУЮ — как в Python. Во внешнюю
            # можно только через `global`.
            #
            # Семантика взята питоновская намеренно: она у языковых моделей в весах. VB6-шная
            # (присваивание внутри процедуры пишет в модульную переменную) удивляла бы автора
            # скрипта, хотя аналогия с VB6 здесь про видимость, а не про запись.
            if self._frame is not None and target.id not in self._globals:
                self._frame[target.id] = value
                return
            self.names[target.id] = value
            return
        if isinstance(target, ast.Subscript):
            container = self.eval_node(target.value)
            if isinstance(target.index, ast.Slice):
                ops.set_slice(self.serotonin, container, *self._границы_среза(target.index), value)
                return
            key = self._ключ_индекса(container, target.index)
            ops.set_item(self.serotonin, container, key, value)
            return
        if isinstance(target, ast.Attribute):
            obj = self.eval_node(target.value)
            setter = ops.resolve_member_write(self.serotonin, obj, target.attr,
                                                 self.registry, self.type_registry)   # нет в списке записи → ошибка
            setter(self.serotonin, value)
            return
        if isinstance(target, (ast.Tuple, ast.List)):
            self._unpack(target.elts, value)
            return
        if isinstance(target, ast.Starred):
            raise TyphonError(ErrorKind.SYNTAX,
                              "starred assignment target must be in a list or tuple", target.pos)
        raise TyphonError(ErrorKind.INTERNAL,
                          "cannot assign to %s" % type(target).__name__, target.pos)

    def _unpack(self, targets, value):
        items = ops.iter_elements(self.serotonin, value)        # снимок элементов
        star_idx = None
        for i, t in enumerate(targets):
            if isinstance(t, ast.Starred):
                if star_idx is not None:
                    raise TyphonError(ErrorKind.SYNTAX,
                                      "multiple starred expressions in assignment", t.pos)
                star_idx = i
        n_targets = len(targets)
        n_items = len(items)
        if star_idx is None:
            if n_items != n_targets:
                raise TyphonError(ErrorKind.VALUE,
                                  ("not enough values to unpack (expected %d, got %d)" if n_items < n_targets else "too many values to unpack (expected %d, got %d)") % (n_targets, n_items), None, guest_type='ValueError')
            for t, v in zip(targets, items):
                self._assign_to(t, v)
            return
        n_before = star_idx
        n_after = n_targets - star_idx - 1
        if n_items < n_before + n_after:
            raise TyphonError(ErrorKind.VALUE,
                              "not enough values to unpack (expected at least %d, got %d)" % (n_before + n_after, n_items),
                              None, guest_type='ValueError')
        for i in range(n_before):
            self._assign_to(targets[i], items[i])
        middle = items[n_before:n_items - n_after]         # середина звёздочке — отдельным списком
        self._assign_to(targets[star_idx].value, ops.make_list(self.serotonin, middle))
        for j in range(n_after):
            self._assign_to(targets[star_idx + 1 + j], items[n_items - n_after + j])

    # ───────── обход с стрессом по глубине ─────────

    def eval_node(self, node):
        self.serotonin.check_running()
        self.depth += 1
        try:
            self.serotonin.stress(1)                            # пол: плата за сам шаг
            # ⚠ ВЫГОРАНИЕ ЗДЕСЬ называет ГЛУБИНУ, а не только «серотонин исчерпан».
            #
            # Испытатель: «ошибка указывает на ОБЪЁМ РАБОТЫ, тогда как причина — ГЛУБИНА.
            # Агент пойдёт оптимизировать циклы рисования». Оптимизировать там нечего.
            #
            # Ловится в МОМЕНТ списания, а не в `run`: к возврату наверх глубина уже
            # раскручена до нуля, и назвать её нечем. Первая версия правки это упустила и не
            # сработала — поймано замером.
            #
            # ⚠ Только когда глубина ЗАМЕТНАЯ (порог 8). На плоском цикле упоминание глубины
            # собьёт так же, как сейчас сбивает её отсутствие.
            try:
                self.serotonin.stress(depth_cost(self.depth))   # экспонента по глубине
            except TyphonError as выгорание:
                if (выгорание.kind == ErrorKind.BURNOUT
                        and self.depth >= ПОРОГ_ГЛУБИНЫ_В_ОТКАЗЕ):
                    raise TyphonError(
                        ErrorKind.BURNOUT,
                        # ⚠ ТЕКСТ ЗАМЕНЯЕТСЯ ЦЕЛИКОМ, а не дописывается к базовому.
                        #
                        # Прочитал склейку глазами (пункт 3 приёмки) и увидел противоречие:
                        #
                        #   базовый:    «Reduce the amount of data or the number of steps»
                        #   надстройка: «reduce the depth rather than the amount of work»
                        #
                        # Сначала «уменьши объём», сразу следом «не объём, а глубину». Модель
                        # получает два взаимоисключающих совета в одном предложении и,
                        # скорее всего, послушает первый — то есть пойдёт оптимизировать
                        # циклы, ровно как в задании про отказы, уводящие не туда.
                        #
                        # Когда причина в глубине, совет про объём не просто лишний — он
                        # ВРЕДЕН. Поэтому здесь своё сообщение, а не приписка к чужому.
                        #
                        # По-английски, как и базовое.
                        "Analysis of the run reports: nesting depth %d was reached. Each level of "
                        "nesting makes the work grow quickly, so this is depth, not volume. "
                        # 0.11.1: глубину дают не только рекурсия, но и
                        # циклы в функциях, вызванных из циклов, — у агента рекурсии не было,
                        # а совет говорил только о ней.
                        "Every block, call and nested expression adds a level: a loop inside "
                        "a function called from a loop is already deep; reduce the depth — "
                        "flatten nested loops and calls, and replace recursion with a loop "
                        "and an explicit stack" % self.depth, выгорание.position)
                raise
            handler = self._handlers.get(type(node))
            if handler is None:
                raise TyphonError(ErrorKind.INTERNAL,
                                  "internal error: unexpected node %s"
                                  % type(node).__name__, node.pos)
            return handler(node)
        finally:
            self.depth -= 1

    # ───────── атомы ─────────

    def _num(self, node):
        return node.value

    def _str(self, node):
        return node.value

    def _bytes(self, node):
        return node.value

    def _fstring(self, node):
        """f-строка: склеиваем литеральные куски и подстановки. Литералы — под стресс по символам;
        подстановки — через наш вывод в текст (format_value/преобразования), а не питоновский."""
        pieces = []
        for part in node.parts:
            # ПОЛ ВЫНЕСЕН НАД УСЛОВИЕМ. Раньше он стоял внутри ветки литерала, и путь через
            # `else` (подстановка) проходил без собственной платы — она делегировалась
            # `_formatted_value`. Слой вооружён сам и не полагается на то, что
            # спишет вызванный; списывать надо ВЕЗДЕ. Оборот цикла — шаг на любом пути.
            self.serotonin.stress(1)                           # пол за оборот: плата за сам шаг
            if isinstance(part, str):                  # литеральный кусок шаблона
                # Длина куска задана ВХОДОМ (текстом программы). Разбор её уже оплатил, но
                # Слой обязан платить сам. Порог 25 бит ≈ 32 МБ: столько
                # текста в ОДНОМ литеральном куске f-строки — уже не программа, а данные,
                # засунутые в исходник.
                self.serotonin.stress_magnitude(len(part), 25)
                self.serotonin.stress(len(part))               # величина
                pieces.append(part)
            else:                                      # FormattedValue
                pieces.append(self._formatted_value(part))
        size = 0
        for piece in pieces:
            self.serotonin.stress(1)
            size += len(piece)
        self.serotonin.stress_magnitude(size, 25)
        self.serotonin.stress(size)
        return "".join(pieces)

    def _formatted_value(self, node):
        """Одно поле f-строки {expr!conv:spec}: вычислить, затем общий финишёр (преобразование +
        указатель) — тот же render.render_field, что и у str.format. Вложенный указатель ({x:{w}})
        здесь уже разобран парсером в под-FString и собирается в строку до финишёра."""
        value = self.eval_node(node.value)
        spec = node.format_spec
        if isinstance(spec, ast.FString):              # вложенный указатель {x:{width}} — мини-шаблон
            spec = self.eval_node(spec)                 # вычисляем его поля и собираем строку указателя
        elif spec is None:
            spec = ""
        return render.render_field(self.serotonin, value, node.conversion, spec)

    def _const(self, node):
        return node.value                 # True / False / None


        """Разложить объявления по таблице до первого исполненного оператора."""
        for оператор in тело:
            if isinstance(оператор, ast.FuncDef):
                if оператор.name in self.functions:
                    raise TyphonError(
                        ErrorKind.NAME,
                        "function %s is defined twice; redefinition is restricted" % оператор.name, оператор.pos)
                # Объявление стоит серотонина: лексер и парсер остро реагируют на `def`.
                self.serotonin.stress(ЦЕНА_ОБЪЯВЛЕНИЯ)
                self.functions[оператор.name] = оператор

    def emit_output(self, текст):
        """Напечатать кусок: оплатить, положить в накопитель, вылить в поток.

        Порядок важен: плата ДО записи. Иначе скрипт, упёршийся в запас на этом же вызове,
        успел бы напечатать бесплатно.
        """
        from . import output_stream as _вывод

        данные = текст.encode("utf-8", "replace")
        if len(данные) > _вывод.МАКСИМУМ_КУСКА:
            raise TyphonError(
                ErrorKind.VALUE,
                # ⚠ Числа (размер куска и его предел) — только в debug.
                "output of a single print is too large", None,
                debug="один print больше %d байт: кадр такого размера бессмыслен "
                      "как наблюдение" % _вывод.МАКСИМУМ_КУСКА)

        # ⚠ Потолок проверяется ДО оплаты: иначе скрипт, упёршийся в предел, платил бы за
        # печать, которой не будет.
        if (self.предел_вывода != _вывод.БЕЗ_ПРЕДЕЛА
                and self._output_bytes + len(данные) > self.предел_вывода):
            raise TyphonError(
                ErrorKind.VALUE,
                # ⚠ Прежний текст называл «вызывающего» и «организм» — прямое палево.
                "the script printed too much output", None,
                debug="исчерпан предел вывода за прогон: напечатано %d, просят ещё %d, "
                      "разрешено %d" % (self._output_bytes, len(данные), self.предел_вывода))

        _вывод.оплатить_печать(self.serotonin, self._output_bytes, len(данные))
        self._output_bytes += len(данные)
        self.output.append(текст)
        if self.output_sink is not None:
            self.output_sink(данные)

    def _собрать_функции(self, тело):
        """Разложить объявления по таблице ДО первого исполненного оператора.

        ⚠ Отложенное разрешение имён: скрипт вида «вызов, ниже объявление» обязан работать.
        Имя разрешается не в момент, когда строка `def` выполнилась, а заранее — это снимает
        класс ошибок «объявил внизу, позвал вверху», а модели так писать естественно.
        """
        for оператор in тело:
            if isinstance(оператор, ast.FuncDef):
                if оператор.name in self.functions:
                    raise TyphonError(
                        ErrorKind.NAME,
                        "function %s is defined twice; redefinition is restricted" % оператор.name, оператор.pos)
                # Объявление стоит серотонина: лексер и парсер остро реагируют на `def`.
                self.serotonin.stress(ЦЕНА_ОБЪЯВЛЕНИЯ)
                self.functions[оператор.name] = оператор
                if self._вложенный_код:
                    self._функции_вложенного_кода.add(оператор.name)

    def _exec_funcdef(self, node):
        """Дефолты вычисляются один раз на def, в текущем окружении."""
        self.serotonin.stress(len(node.params))
        values = []
        for expr in node.defaults:
            self.serotonin.stress(1)
            values.append(self.eval_node(expr) if expr is not None else None)
        # Дефолт может вызвать exec/функцию, удаляющую объявление. Не публикуем
        # значения старого объявления под именем уже заменённого или удалённого.
        if self.functions.get(node.name) is node:
            self._function_defaults[node.name] = values
        return None

    def _exec_return(self, node):
        значение = self.eval_node(node.value) if node.value is not None else None
        raise _Возврат(значение)

    # ───────── with (0.9.0) ─────────

    def _закрыватель(self, значение, pos):
        """Как закрыть значение на выходе из `with`, или отказ — значение не закрывается.

        ⚠ Механизм НЕ ЗНАЕТ типы поимённо. Закрываемость объявляется в одном месте у каждого
        вида значений:

            файл скрипта      `DANGER_files.закрываемый` / `закрыть` — тот же путь, что
                              `f.close()` из скрипта
            объект фасада     освобождающий метод типа (`@typhon_release`) — тот же путь,
                              что его вызов из скрипта (`DANGER_calls.вызвать_метод`),
                              освобождение идемпотентно

        Новый закрываемый вид встаёт сюда одной веткой, без правки остального `with`.

        Вход проверяет и живость: `with f:` на закрытом файле в Python — `ValueError`, на
        освобождённом объекте — тот же отказ, что любое обращение к нему.
        """
        from .values import DANGER_files as _файлы
        from .values import DANGER_handles as _хэндлы
        from .values import DANGER_calls as _вызовы
        if _файлы.закрываемый(значение):
            значение._открыт()
            return lambda: _файлы.закрыть(self.serotonin, значение)
        if _хэндлы.is_handle(значение) and self.type_registry is not None:
            метод = self.type_registry.release_name_of(значение._type_name)
            if метод is not None:
                # Мёртвый — отказ. Живость спрашиваем у РЕЕСТРА, не через истинность: с 0.10.0
                # истинность объекта зовёт `@typhon_bool` фасада, а `with` его не просил.
                if not self.registry.is_live(self.serotonin,
                                             self.registry.номер_своего(значение)):
                    raise TyphonError(ErrorKind.TYPE, "stale reference", None,
                                      debug="недействительный хэндл (нет в реестре прогона)")
                return lambda: _вызовы.вызвать_метод(
                    self.serotonin, self.registry, self.type_registry, значение, метод, [], {})
        raise TyphonError(
            ErrorKind.TYPE,
            "'%s' object does not support the context manager protocol"
            % ops.type_name(значение), pos, guest_type='TypeError')

    def _exec_with(self, stmt):
        """Обычная раскрутка закрывает вошедшие ресурсы до внешнего except."""
        self.serotonin.stress(1)
        entered = []
        pending = None
        try:
            for item in stmt.items:
                self.serotonin.stress(1)
                value = self.eval_node(item.expr)
                close = self._закрыватель(value, item.pos)
                entered.append(close)
                if item.target is not None:
                    self._assign_to(item.target, value)
            self._exec_block(stmt.body)
        except TyphonError as error:
            pending = self._ordinary(error)
        except (_Break, _Continue, _Exit, _Возврат) as control:
            pending = control
        for close in reversed(entered):
            self.serotonin.stress(1)
            try:
                close()
            except TyphonError as error:
                self._ordinary(error)
                if isinstance(pending, TyphonError) and error is not pending:
                    self._exception_value(error)._cause = self._exception_value(pending)
                pending = error
        if pending is not None:
            raise pending

    # ───────── import (0.9.0) ─────────

    def _модули_прогона(self):
        """Модули, доступные ЭТОМУ прогону: имя → значение (или пространство фасада).

        Встроенные (`math`, `re`, `tre`), `os` и `os.path` при файлах скрипта, модули фасадов,
        выданных прогону (`python_modules`). Фасад, не выданный прогону, сюда не попадает —
        и неотличим от несуществующего модуля.
        """
        self.serotonin.stress(1)
        модули = builtins.import_modules()
        if self.script_fs is not None:
            модули["os"] = self.script_fs.os
            модули["os.path"] = self.script_fs.os_path
        for имя, пространство in self._модули_фасадов().items():
            self.serotonin.stress(1)
            self.serotonin.stress(len(имя))
            модули[имя] = пространство
        return модули

    def _модули_фасадов(self):
        """Модули Python, которые заменяют фасады этого прогона: имя → `ПространствоФасада`."""
        from .values import DANGER_imports as _импорт
        return _импорт.модули_фасадов(self)

    def _проверить_контекст_импорта(self, pos):
        self.serotonin.stress(1)
        if self._frame is not None:
            # Строка exec разбирается отдельно: повторяем проверку в исполнителе.
            raise TyphonError(ErrorKind.PYTHON_MISMATCH,
                              "import inside a function is blocked, including eval/exec; "
                              "move it to the top level", pos, mismatch="import-nested")

    def _exec_import(self, node):
        self._проверить_контекст_импорта(node.pos)
        from .values import DANGER_imports as _импорт
        модули = self._модули_прогона()
        for полное, прозвище in node.names:
            значение = _импорт.найти_модуль(self, модули, полное, node.pos)
            if прозвище is not None:
                self._связать_имя(прозвище, значение)
                continue
            # `import os.path` — как в Python, связывает ПЕРВЫЙ компонент.
            голова = полное.split(".", 1)[0]
            if голова in _ВСТРОЕННЫЕ_МОДУЛИ:
                # Имя встроенного модуля уже доступно — связывать нечего. Но импорт, как в
                # Python, ПЕРЕВЯЗЫВАЕТ имя: переменная `math = 5` до него уходит, и `math`
                # снова модуль.
                self._прозвища.pop(голова, None)
                self.names.pop(голова, None)
            elif голова in модули:
                # Модуль фасада (`import docx`): имени в языке нет, его связывает импорт.
                self._связать_имя(голова, модули[голова])
            else:
                # `import a.b`, где есть только `a.b`: в Python голова — пакет. Здесь пакета
                # как значения нет, и честнее сказать это, чем связать что-то не то.
                _импорт.нет_модуля(self, модули, голова, node.pos)
        return None

    def _exec_import_from(self, node):
        self._проверить_контекст_импорта(node.pos)
        from .values import DANGER_imports as _импорт
        if node.level:
            # Относительный импорт — как модуль, которого нет (ТЗ 4.2).
            _импорт.нет_модуля(self, self._модули_прогона(), "." * node.level + node.module,
                               node.pos, relative=True)
        модули = self._модули_прогона()
        if node.names and node.names[0][0] == "*":
            # Запрет формы не становится перехватываемым из-за отсутствия модуля.
            self.serotonin.stress(len(node.module))
            _импорт.отказ_звёздочке(self, модули.get(node.module), node.module, node.pos)
        модуль = _импорт.найти_модуль(self, модули, node.module, node.pos)
        for имя, прозвище in node.names:
            вид, что = _импорт.член_модуля(self, модуль, node.module, имя, node.pos)
            куда = прозвище if прозвище is not None else имя
            if вид == "функция":
                self._прозвища[куда] = (модуль, имя)
                # Переменная с тем же именем выиграла бы у прозвища (порядок в `_name`):
                # импорт, как в Python, ПЕРЕВЯЗЫВАЕТ имя — прежняя переменная уходит.
                self.names.pop(куда, None)
            else:
                self._связать_имя(куда, что)
        return None

    def _связать_имя(self, имя, значение):
        """Связать имя на верхнем уровне. Прозвище функции с тем же именем снимается."""
        self.serotonin.stress(1)
        self.serotonin.stress(len(имя))
        self._прозвища.pop(имя, None)
        self.names[имя] = значение

    def _exec_global(self, node):
        if self._frame is None:
            # На верхнем уровне `global` бессмыслен: там и так всё глобальное. Молча
            # проглотить значило бы оставить автора в уверенности, что он что-то объявил.
            raise TyphonError(
                ErrorKind.NAME,
                "global declaration not allowed at module level", node.pos)
        for имя in node.names:
            self._globals.add(имя)
        return None

    # ───────── del (0.10.0, флаг `allow_del`) ─────────

    def _exec_delete(self, node):
        """`del a, b[i], c.x` — слева направо, как в Python. Цена — `ops.ЦЕНА_DEL` за каждую
        цель плюс работа (см. `DANGER_ops`). Без флага сюда не попасть: разбор даёт отказ."""
        for цель in node.targets:
            self._удалить(цель)
        return None

    def _удалить(self, цель):
        if isinstance(цель, ast.Name):
            self._удалить_имя(цель)
            return
        if isinstance(цель, ast.Subscript):
            контейнер = self.eval_node(цель.value)               # сначала контейнер, как в Python
            индекс = цель.index
            if isinstance(индекс, ast.Slice):
                ops.del_slice(self.serotonin, контейнер, *self._границы_среза(индекс))
                return
            ops.del_item(self.serotonin, контейнер, self._ключ_индекса(контейнер, индекс))
            return
        if isinstance(цель, ast.Attribute):
            ops.delete_member(self.serotonin, self.eval_node(цель.value), цель.attr,
                              self.registry, self.type_registry)
            return
        if isinstance(цель, (ast.Tuple, ast.List)):
            for элемент in цель.elts:                            # `del (a, b)` — по одной
                self._удалить(элемент)
            return
        raise TyphonError(ErrorKind.INTERNAL,
                          "internal error: cannot delete %s" % type(цель).__name__, цель.pos)

    def _удалить_имя(self, узел):
        """`del имя`. Как в Python: внутри функции имя ЛОКАЛЬНОЕ (если не `global`), даже когда
        снаружи есть такое же; удаляется привязка, а не объект — объект пакета остаётся жить
        до конца прогона (его освобождает `release`/`with`, а не `del`)."""
        имя = узел.id
        self.serotonin.stress(ops.ЦЕНА_DEL)                       # пол: удаление
        self.serotonin.stress(len(имя))                           # имя — из исходника
        if self._frame is not None and имя not in self._globals:
            if имя in self._frame:
                del self._frame[имя]
                return
            raise TyphonError(
                ErrorKind.NAME,
                "local variable %r referenced before assignment; declare 'global %s' "
                "to delete the outer one" % (имя, имя), узел.pos, guest_type='UnboundLocalError')
        # ⚠ Порядок — как у чтения (`_name`): функция первой. Иначе `del f` при переменной и
        # функции с одним именем снял бы не то, что видит чтение.
        if имя in self.functions:
            del self.functions[имя]
            self._function_defaults.pop(имя, None)
            return
        if имя in self.names:
            del self.names[имя]
            return
        if имя in self._прозвища:                                 # `from math import sqrt`
            del self._прозвища[имя]
            return
        _имя_не_найдено(имя, узел.pos)

    def _вызвать_функцию(self, объявление, аргументы, pos, keywords, defaults):
        """Вызвать подпрограмму. Возвращает её значение.

        ⚠ Глубина увеличивается ТА ЖЕ САМАЯ, что у выражений (`self.depth`), а не отдельная.
        Разделение на два счётчика как раз и скрывало опасность: питоновский стек платит за
        ПРОИЗВЕДЕНИЕ глубин, и каждая мера порознь этого не видела.

        Следствие принято осознанно: предел рекурсии зависит от того, что в теле. Рекурсия с
        тяжёлым телом опаснее рекурсии с лёгким — и теперь это видно.
        """
        from .values.DANGER_argbind import bind_function
        новый_кадр = bind_function(self.serotonin, объявление, defaults, аргументы, keywords)
        прежний_кадр, прежние_global = self._frame, self._globals
        прежние_присв = self._присваиваемые
        # Какие имена тело присваивает: нужно, чтобы отличить «читают локальную до
        # присваивания» от «читают внешнюю» и дать первому рецепт.
        locals_assigned = _присваиваемые_имена(self.serotonin, объявление.body)
        self._frame, self._globals = новый_кадр, set()
        self._присваиваемые = locals_assigned
        self.depth += 1
        try:
            # ⚠ Отдельного предела глубины НЕТ и не нужно: экспонента по `self.depth` съедает
            # запас раньше, чем питоновский стек упрётся в свою стену. Это и проверяется
            # тестом «рекурсия у порога умирает выгоранием, а не питоновским исключением» —
            # если после рефакторинга кадров станет больше, тест упадёт сам.
            self.serotonin.stress(depth_cost(self.depth))
            последнее = None
            # Тело функции из `exec` пронумеровано от начала строки-аргумента: его строки
            # ошибке не ставим, её пометит строка скрипта с вызовом.
            вложенная = объявление.name in self._функции_вложенного_кода
            if вложенная:
                self._вложенный_код += 1
            try:
                for оператор in объявление.body:
                    последнее = self._exec(оператор)
            except _Возврат as в:
                return в.значение
            finally:
                if вложенная:
                    self._вложенный_код -= 1
            # ⚠ Без `return` значением становится ПОСЛЕДНЕЕ ВЫРАЖЕНИЕ — та же конвенция, что
            # у скрипта целиком. `return` при этом тоже есть: модель напишет его инстинктивно.
            return последнее
        finally:
            self.depth -= 1
            self._frame, self._globals = прежний_кадр, прежние_global
            self._присваиваемые = прежние_присв

    def _name(self, node):
        if self._frame is not None:
            if node.id in self._frame:
                return self._frame[node.id]
            # ⚠ Имя присваивается где-то в теле, но читается ДО присваивания. В Python это
            # ловится через `print` за секунды, здесь — никак: консоли у автора нет.
            #
            # Поэтому текст обязан давать РЕЦЕПТ, а не только диагноз.
            if node.id not in self._globals and node.id in self._присваиваемые:
                raise TyphonError(
                    ErrorKind.NAME,
                    "local variable %r referenced before assignment; declare 'global %s' "
                    "to use the outer one"
                    % (node.id, node.id), node.pos, guest_type="UnboundLocalError")
        # ⚠ Имя функции без скобок — «функция не является значением», а не «имя не
        # определено». Разные ошибки требуют разных действий: во втором случае автор ищет
        # опечатку, в первом — понимает, что так нельзя.
        if node.id in self.functions:
            raise TyphonError(
                ErrorKind.PYTHON_MISMATCH,
                "`%s` is a function, not a value: it can only be called. Write `%s(...)`. %s"
                % (node.id, node.id, _ПРИПИСКА), node.pos, mismatch="func-as-value")
        if node.id in self.names:
            if node.id in self.input_reads:
                self.input_reads[node.id] += 1      # обращение к входной переменной (учёт доступа)
            return self.names[node.id]
        # ⚠ ФАЙЛЫ СКРИПТА (флаг `script_files`). Без флага — ни одной из этих веток, и `os` с
        # `open` дают прежние отказы, побайтно как в 0.8.1.
        if self.script_fs is not None:
            if node.id == "os":
                self.serotonin.stress(1)
                return self.script_fs.os
            if node.id == "open":
                raise TyphonError(
                    ErrorKind.PYTHON_MISMATCH,
                    "`open` is a built-in function, not a value: it can only be called, "
                    "`open(...)`. %s" % _ПРИПИСКА, node.pos, mismatch="func-as-value")
        # ⚠ ПРОЗВИЩЕ ФУНКЦИИ (`from math import sqrt`) без вызова — тот же отказ, что у
        # `math.sqrt` без вызова: функция не значение. Переменная с тем же именем выше по
        # порядку уже выиграла — как в Python, присваивание делает имя переменной.
        прозвище = self._прозвища.get(node.id)
        if прозвище is not None:
            ops._член_как_значение(прозвище[0], прозвище[1])
        module = builtins.get_module(node.id)       # модули-пространства (re) доступны без import
        if module is not None:
            return module
        # ⚠ ИМЯ ТИПА — ЗАКОННОЕ ЗНАЧЕНИЕ. Проверяется ПЕРВЫМ, до встроек.
        #
        # Имя одно на тип и на преобразование: `int` возвращает тип, `int("5")` вызывает
        # встройку. Разведёнными они были, пока типы не были значениями; теперь разводить
        # нечего, и прежний отказ `type-as-value` для этих имён ИСЧЕЗ.
        #
        # Порядок важен: имена вроде `int`, `list`, `str` — ещё и встройки, и не проверь мы
        # тип первым, они ушли бы в ветку `func-as-value` и дали отказ вместо значения.
        if node.id in _ИМЕНА_ТИПОВ or exceptions.type_by_name(node.id) is not None:
            from .values import DANGER_types as _типы
            # Цена как за обращение к имени плюс длина: тип не должен оказаться ДЕШЕВЛЕ
            # строки, которую он заменил.
            self.serotonin.stress(1)
            self.serotonin.stress(len(node.id))
            return _типы.тип_по_имени(node.id)

        # ⚠ 0.11.0: ГОЛОГО ИМЕНИ ТИПА ПАКЕТА НЕТ. Тип пакета берётся оттуда, откуда в Python:
        # `Image.Image`, `from openpyxl.styles import Font` (`TYPHON_EXPORTS` модуля фасада).
        # `Font` без импорта — `name 'Font' is not defined`, как в Python.

        # ⚠ ВСТРОЙКА БЕЗ СКОБОК: имя существует, но значением не является.
        #
        # Прежний текст говорил «имя 'abs' не определено» — и это ПРОСТО НЕВЕРНО: `abs` есть.
        # Автор скрипта читает «не определено», ищет опечатку и не находит; отказ неотличим
        # от отказа на настоящую опечатку.
        #
        # Вылезло на `sorted([3,1], key=abs)` — питоновская форма, которую модель напишет
        # первой. Правильный ответ: встройки нельзя передавать, потому что функции здесь не
        # значения; то же правило, что уже названо для своих функций.
        # ⚠ ПОРЯДОК ПРОВЕРОК ВАЖЕН, и первая версия его перепутала.
        #
        # `list`, `int`, `str`, `dict`, `set`, `tuple`, `bytes`, `float`, `bool` — И встройки
        # (преобразование типа), И имена типов. Проверив сначала «встройка», мы отвечали на
        # `isinstance(x, list)` советом «вызови list(...)» — верным для одного смысла и
        # бесполезным для того, зачем имя написали.
        #
        # Поэтому для таких имён рецепт ОБЪЕДИНЁННЫЙ: назвать оба применения и дать оба
        # написания.
        # ⚠ Здесь стояли три ветки `type-as-value`: объединённый рецепт для имён,
        # бывших И встройками, отдельный для встроек и отдельный для имён типов.
        #
        # Все три СТАЛИ НЕДОСТИЖИМЫ: имена типов теперь законные значения и перехватываются
        # выше. Оставлять мёртвый код «на всякий случай» нельзя — он выглядит работающим и
        # при следующей правке кто-то будет чинить его вместо живого.
        #
        # Признак `type-as-value` в проверке мутациями сохранён: он ловит обратную ошибку —
        # `func-as-value` для встроек без вызова, который никуда не делся.
        встройка = builtins.is_builtin(node.id)
        if встройка:
            raise TyphonError(
                ErrorKind.PYTHON_MISMATCH,
                "`%s` is a built-in function, not a value: it can only be called, "
                "`%s(...)`. Functions are not values here, so they cannot be passed as "
                "arguments either -- `sorted(x, key=%s)` will not work. %s"
                % (node.id, node.id, node.id, _ПРИПИСКА), node.pos,
                mismatch="func-as-value")

        # ⚠ ЛИТЕРАЛЫ В НИЖНЕМ РЕГИСТРЕ — то же самое, но записка их не называла.
        #
        # `true`, `false`, `null`, `nil` — привычка из других языков. Прежний отказ говорил
        # просто «имя не определено», то есть рецепта не было ВОВСЕ, а для `none` он хотя бы
        # был неполным. Автор идёт искать опечатку в имени переменной, которой нет.
        замена = _ЧУЖИЕ_ЛИТЕРАЛЫ.get(node.id)
        if замена is not None:
            raise TyphonError(
                ErrorKind.PYTHON_MISMATCH,
                # ⚠ Текст взят у соседей ЦЕЛИКОМ, не усреднён: кто-то должен быть
                # источником, иначе при каждой правке будем сводить заново.
                "name '%s' is not defined: the constant is spelled `%s` (capital letter). %s"
                % (node.id, замена, _ПРИПИСКА), node.pos, mismatch="literal-case")
        _имя_не_найдено(node.id, node.pos)

    # ───────── операции ─────────

    def _binop(self, node):
        left = self.eval_node(node.left)
        right = self.eval_node(node.right)
        func = _BINOPS.get(node.op)
        if func is None:
            raise TyphonError(ErrorKind.INTERNAL, "internal error: unknown operator %r" % node.op, node.pos)
        # Через `ops.binary`: объект пакета с любой стороны — протокол объекта (0.10.0).
        return ops.binary(self.serotonin, node.op, left, right)

    def _unaryop(self, node):
        x = self.eval_node(node.operand)
        if node.op == "-":
            return ops.neg(self.serotonin, x)
        if node.op == "+":
            return ops.pos(self.serotonin, x)
        if node.op == "~":
            return ops.invert(self.serotonin, x)
        if node.op == "not":
            return ops.not_(self.serotonin, x, self.registry)
        raise TyphonError(ErrorKind.INTERNAL, "internal error: unknown unary operator %r" % node.op, node.pos)

    def _boolop(self, node):
        # and / or с обрывом, ВОЗВРАЩАЮТ операнд (не логическое)
        result = None
        if node.op == "and":
            for v in node.values:
                result = self.eval_node(v)
                if not ops.truthiness(self.serotonin, result, self.registry):
                    return result          # первый ложный — он и есть результат
            return result                  # все истинны — последний операнд
        else:                              # "or"
            for v in node.values:
                result = self.eval_node(v)
                if ops.truthiness(self.serotonin, result, self.registry):
                    return result          # первый истинный — он и есть результат
            return result                  # все ложны — последний операнд

    def _compare(self, node):
        # цепочка a < b <= c: каждый операнд считается ОДИН раз, обрыв на первом ложном
        left = self.eval_node(node.left)
        for op, comp_node in zip(node.ops, node.comparators):
            right = self.eval_node(comp_node)
            if not self._cmp(op, left, right):
                return False
            left = right
        return True

    def _cmp(self, op, a, b):
        if op == "<":      return ops.lt(self.serotonin, a, b)
        if op == "<=":     return ops.le(self.serotonin, a, b)
        if op == ">":      return ops.gt(self.serotonin, a, b)
        if op == ">=":     return ops.ge(self.serotonin, a, b)
        if op == "==":     return ops.equal(self.serotonin, a, b)
        if op == "!=":     return ops.not_equal(self.serotonin, a, b)
        if op == "is":     return ops.is_(self.serotonin, a, b)
        if op == "is not": return not ops.is_(self.serotonin, a, b)
        if op == "in":     return ops.contains(self.serotonin, a, b)
        if op == "not in": return not ops.contains(self.serotonin, a, b)
        raise TyphonError(ErrorKind.INTERNAL, "internal error: unknown comparison %r" % op, None)

    def _ifexp(self, node):
        if ops.truthiness(self.serotonin, self.eval_node(node.test), self.registry):
            return self.eval_node(node.body)
        return self.eval_node(node.orelse)

    def _namedexpr(self, node):
        # морж target := value ; target — Name. Пишем в пространство имён, возвращаем значение.
        value = self.eval_node(node.value)
        self.names[node.target.id] = value
        return value

    # ───────── коллекции и доступ ─────────

    def _sequence_elements(self, nodes, *, for_call=False):
        elements = []
        for node in nodes:
            if isinstance(node, ast.Starred):
                self.serotonin.stress(1)
                values = ops.iter_stream(self.serotonin, self.eval_node(node.value))
            else:
                values = (self.eval_node(node),)
            for value in values:
                if for_call:
                    self.serotonin.stress_magnitude(len(elements) + 1, _АРГУМЕНТЫ_БИТ)
                self.serotonin.stress(1)
                elements.append(value)
        return elements

    def _mapping_pairs(self, node):
        self.serotonin.stress(1)
        return ops.unpack_mapping(self.serotonin, self.eval_node(node.value))

    def _list(self, node):
        return ops.make_list(self.serotonin, self._sequence_elements(node.elts))

    def _tuple(self, node):
        return ops.make_tuple(self.serotonin, self._sequence_elements(node.elts))

    def _dict(self, node):
        pairs = []
        for key, value in zip(node.keys, node.values):
            if key is None:
                for pair in self._mapping_pairs(value):
                    self.serotonin.stress(1)
                    pairs.append(pair)
            else:
                self.serotonin.stress(1)
                pairs.append((self.eval_node(key), self.eval_node(value)))
        return ops.make_dict(self.serotonin, pairs)

    def _subscript(self, node):
        container = self.eval_node(node.value)
        index = node.index
        if isinstance(index, ast.Slice):
            start, stop, step = self._границы_среза(index)
            return ops.get_slice(self.serotonin, container, start, stop, step)
        key = self._ключ_индекса(container, index)
        return ops.get_item(self.serotonin, container, key)

    def _границы_среза(self, index):
        self.serotonin.stress(1)
        start = self.eval_node(index.lower) if index.lower is not None else None
        stop = self.eval_node(index.upper) if index.upper is not None else None
        step = self.eval_node(index.step) if index.step is not None else None
        return start, stop, step

    def _ключ_индекса(self, container, index):
        """Ключ индекса — кроме одиночного среза (у того свой путь).

        ⚠ 0.10.0: кортеж со срезами (`img[0:10, 5:20]`) законен только у объекта пакета — он
        получает кортеж питоновских `slice`. У значений языка — тексты Python: список не
        индексируется кортежем, словарю срез не ключ."""
        if not isinstance(index, ast.Tuple):
            return self.eval_node(index)
        self.serotonin.stress(len(index.elts))
        if not any(isinstance(э, ast.Slice) for э in index.elts):
            return self.eval_node(index)
        части = []
        for э in index.elts:
            self.serotonin.stress(1)
            if isinstance(э, ast.Slice):
                части.append(ops._срез_для_объекта(*self._границы_среза(э)))
            else:
                части.append(self.eval_node(э))
        if type(container) is ops._ХЭНДЛ:
            self.serotonin.stress(len(части))
            return tuple(части)
        if isinstance(container, (list, tuple, str, bytes)):
            raise TyphonError(ErrorKind.TYPE, "%s indices must be integers or slices, not "
                              "tuple" % ops.type_name(container), index.pos, guest_type='TypeError')
        if ops.type_name(container) == "dict":
            raise TyphonError(ErrorKind.TYPE, "unhashable type: 'slice'", index.pos, guest_type='TypeError')
        raise TyphonError(ErrorKind.TYPE, "'%s' object is not subscriptable"
                          % ops.type_name(container), index.pos, guest_type='TypeError')

    def _attribute(self, node):
        value = self.eval_node(node.value)
        return ops.read_member(self.serotonin, value, node.attr, self.registry, self.type_registry)

    # ───────── вызовы ─────────

    def _call_arguments(self, arg_nodes, kw_nodes):
        args = self._sequence_elements(arg_nodes, for_call=True)
        kwargs = {}
        for node in kw_nodes:
            if isinstance(node, ast.MappingUnpack):
                pairs = self._mapping_pairs(node)
            else:
                pairs = ((node.arg, self.eval_node(node.value)),)
            for name, value in pairs:
                self.serotonin.stress(1)
                if not isinstance(name, str):
                    raise TyphonError(ErrorKind.TYPE, "keywords must be strings",
                                      node.pos, guest_type="TypeError")
                self.serotonin.stress(len(name))
                if name in kwargs:
                    raise TyphonError(ErrorKind.TYPE,
                                      "got multiple values for keyword argument %r" % name[:120],
                                      node.pos, guest_type="TypeError")
                self.serotonin.stress_magnitude(len(kwargs) + 1, _АРГУМЕНТЫ_БИТ)
                self.serotonin.stress(1)
                kwargs[name] = value
        return args, kwargs

    def _call(self, node):
        func = node.func
        if isinstance(func, ast.Attribute):
            return self._call_method(func, node.args, node.keywords)
        if isinstance(func, ast.Name):
            return self._call_named(func, node.args, node.keywords)
        # любой другой вызываемый (например, (выражение)(...)) — вычислим и сообщим, что не зовётся
        value = self.eval_node(func)
        return self._вызвать_значение(value, node.args, node.keywords, node.pos)

    def _вызвать_значение(self, value, arg_nodes, kw_nodes, pos):
        """Вызов ЗНАЧЕНИЯ. Зовётся только тип пакета (0.11.0): `Font(bold=True)` после
        `from openpyxl.styles import Font` — как класс в Python (`@typhon_constructor`). Всё
        прочее — `'X' object is not callable`."""
        from .values import DANGER_types as _типы
        ключ = _типы.ключ_пакета(value) if _типы.это_тип(value) else None
        if exceptions.type_name(value) is not None:
            self.serotonin.stress(1)
            args, kwargs = self._call_arguments(arg_nodes, kw_nodes)
            if kwargs:
                raise TyphonError(ErrorKind.TYPE, "exception constructors take no keyword arguments",
                                  guest_type="TypeError")
            return exceptions.create(self.serotonin, value, args)
        if ключ is None:
            raise TyphonError(ErrorKind.TYPE,
                              "'%s' object is not callable" % ops.type_name(value), pos, guest_type='TypeError')
        args, kwargs = self._call_arguments(arg_nodes, kw_nodes)
        from .values import DANGER_calls as _вызовы
        return _вызовы.вызвать_тип(self.serotonin, self.registry, self.type_registry, ключ,
                                   args, kwargs)

    def _call_method(self, attr_node, arg_nodes, kw_nodes):
        # x.метод(...) — порядок как в Python: объект, разрешение метода, потом аргументы (позиционные,
        # затем именованные). Связывание имён по спецификации метода прячется в обёртке слоя значений;
        # метод, не принимающий именованных аргументов, отвергнет их там же чистой ошибкой.
        value = self.eval_node(attr_node.value)
        method = ops.resolve_method(self.serotonin, value, attr_node.attr,
                                   self.registry, self.type_registry)   # нет метода → чистая ошибка
        args, kwargs = self._call_arguments(arg_nodes, kw_nodes)
        return method(self.serotonin, args, kwargs)         # value уже привязан внутри (см. resolve_method)

    def _call_named(self, name_node, arg_nodes, kw_nodes):
        # имя как функция. Переменная-значение функцией не является; иначе ищем встроенную (слой 6).
        name = name_node.id
        # ⚠ Своя функция проверяется ПЕРВОЙ: иначе имя, совпавшее со встроенной, молча
        # позвало бы встроенную, и автор скрипта не понял бы, почему его функция не
        # вызывается.
        if name in self.functions:
            # Разрешаем цель ДО аргументов: их вычисление может удалить или
            # переобъявить имя через exec. Текущий вызов держит своё объявление.
            declaration = self.functions[name]
            defaults = self._function_defaults.get(name)
            аргументы, keywords = self._call_arguments(arg_nodes, kw_nodes)
            return self._вызвать_функцию(declaration, аргументы, name_node.pos,
                                         keywords, defaults)
        if self._frame is not None and name in self._frame:
            значение = self._frame[name]
            return self._вызвать_значение(значение, arg_nodes, kw_nodes, name_node.pos)
        if name in self.names:
            return self._вызвать_значение(self.names[name], arg_nodes, kw_nodes,
                                          name_node.pos)
        # ⚠ ПРОЗВИЩЕ ФУНКЦИИ МОДУЛЯ: `sqrt(2)` после `from math import sqrt` значит ровно
        # `math.sqrt(2)` — тот же путь разрешения метода, та же цена.
        прозвище = self._прозвища.get(name)
        if прозвище is not None:
            модуль, член = прозвище
            method = ops.resolve_method(self.serotonin, модуль, член,
                                        self.registry, self.type_registry)
            args, kwargs = self._call_arguments(arg_nodes, kw_nodes)
            return method(self.serotonin, args, kwargs)
        if name == "open" and self.script_fs is not None:
            from .values import DANGER_files as _файлы
            args, kwargs = self._call_arguments(arg_nodes, kw_nodes)
            return _файлы.открыть(self.script_fs, self.serotonin, args, kwargs)
        if exceptions.type_by_name(name) is not None:
            return self._вызвать_значение(self._name(name_node), arg_nodes, kw_nodes, name_node.pos)
        if not builtins.is_builtin(name):
            _имя_не_найдено(name, name_node.pos)
        args, kwargs = self._call_arguments(arg_nodes, kw_nodes)
        try:
            return builtins.call(self, name, args, kwargs)
        except TyphonError as error:
            if error.kind not in _БЕЗ_СТРОКИ and not self._вложенный_код:
                error.приписать_позицию(name_node.pos)
            raise

    # ───────── включения списков и словарей ─────────

    def _listcomp(self, node):
        out = []
        self._run_comprehension(node.generators, lambda: out.append(self.eval_node(node.elt)))
        return ops.make_list(self.serotonin, out)

    def _dictcomp(self, node):
        pairs = []

        def emit():
            k = self.eval_node(node.key)
            v = self.eval_node(node.value)
            pairs.append((k, v))

        self._run_comprehension(node.generators, emit)
        return ops.make_dict(self.serotonin, pairs)

    def _set(self, node):
        elements = self._sequence_elements(node.elements)
        return ops.make_set(self.serotonin, elements)            # дедуп + проверка элементов внутри

    def _setcomp(self, node):
        elements = []
        self._run_comprehension(node.generators, lambda: elements.append(self.eval_node(node.elt)))
        return ops.make_set(self.serotonin, elements)

    def _run_comprehension(self, generators, emit):
        # «запомнить-вернуть» по ВСЕМ именам цели: переменные включения не утекают,
        # области видимости не вводим — точечно восстанавливаем имена целей после генератора.
        names = set()
        for gen in generators:
            self._collect_target_names(gen.target, names)
        saved = {n: self.names[n] for n in names if n in self.names}
        try:
            self._comp_loop(generators, 0, emit)
        finally:
            for n in names:
                if n in saved:
                    self.names[n] = saved[n]
                else:
                    self.names.pop(n, None)

    def _comp_loop(self, generators, i, emit):
        if i == len(generators):
            emit()                                   # все «for» пройдены — выпускаем элемент
            return
        gen = generators[i]
        items = ops.iter_stream(self.serotonin, self.eval_node(gen.iter))
        for item in items:
            self._assign_to(gen.target, item)
            keep = True
            for cond in gen.ifs:                     # все if должны быть истинны (с обрывом)
                if not ops.truthiness(self.serotonin, self.eval_node(cond), self.registry):
                    keep = False
                    break
            if keep:
                self._comp_loop(generators, i + 1, emit)

    def _collect_target_names(self, target, acc):
        if isinstance(target, ast.Name):
            acc.add(target.id)
        elif isinstance(target, ast.Starred):
            self._collect_target_names(target.value, acc)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for t in target.elts:
                self._collect_target_names(t, acc)
        # иные цели (индекс/атрибут) имён не вводят — запоминать нечего


# ───────── удобные точки входа ─────────

def evaluate(serotonin, module, names=None):
    """Выполнить уже разобранный модуль, вернуть результат. `names` — необязательное
    начальное пространство имён (входные данные 5.7, уже импортированные).

    RecursionError перехватываем как страховку: стресс по глубине должен исчерпать
    серотонин задолго до стены стека Python, но если вдруг нет — отдаём чистую ошибку, не сбой."""
    try:
        return Evaluator(serotonin, names).run(module)
    except RecursionError:
        raise TyphonError(ErrorKind.INTERNAL, "maximum recursion depth exceeded", None,
                            debug="слишком глубокая вложенность обхода")


def run_source(serotonin, source):
    """Исходник → токены → дерево → результат. Один серотонин на весь конвейер."""
    return evaluate(serotonin, parse(serotonin, tokenize(serotonin, source)))


# ───────── публичный интерфейс запуска (5.7) ─────────

class RunResult:
    """Конверт результата запуска. Поля:
      ok              — успешно ли (логическое);
      value           — значение программы (последнее выражение верхнего уровня, иначе
                        «ничего»); при ошибке — «ничего»;
      serotonin_remaining  — остаток серотонина (потрачено = стартовый серотонин − остаток); отдаётся и при
                        ошибке;
      error           — None при успехе, иначе наш структурный TyphonError (вид/текст/позиция).
                        Сырая питоновская диагностика наружу не уходит никогда;
      trace           — записи, которые фасады оставили ХОСТУ. У каждой два поля:
                        `text` — написан нашим кодом, можно показывать агенту;
                        `detail` — произведён или назван СКРИПТОМ, агенту НЕ показывать.
                        Разделение структурное: склеить их нельзя по построению.
                        Заполняется только питоновским кодом фасада; из языка не дотянуться;
      input_reads     — словарь {имя входной переменной: сколько раз код её прочитал}. Каждый вход
                        присутствует (непрочитанный — со значением 0). 0 == код к этим данным НЕ
                        обращался (твёрдая гарантия: к значению входа нельзя добраться, не прочитав
                        его имя). Заполняется и при ошибке — учётом до точки сбоя. Аварийные исходы
                        границы процесса (крах/таймаут/протокол) дают пустой словарь."""
    __slots__ = ("ok", "value", "serotonin_remaining", "error", "input_reads", "trace",
                 "files_touched", "output")

    def __init__(self, ok, value, serotonin_remaining, error, input_reads=None, trace=None,
                 files_touched=None, output=None):
        self.ok = ok
        self.value = value
        # ⚠ Выгоревший прогон сообщает НОЛЬ. В отдельном процессе остаток из заголовка кадра —
        # это ещё и запас, на котором хозяин распаковал ответ с trace (урезать его нельзя:
        # спасённые сообщения потерялись бы на распаковке). Поэтому распаковка идёт на нём, а
        # отчёт — здесь, в одном месте для всех путей. Раньше из исполнителя приезжало 3721
        # при любом запасе — служебный запас упаковки, а не остаток прогона.
        if error is not None and getattr(error, "kind", None) == ErrorKind.BURNOUT:
            serotonin_remaining = 0
        self.serotonin_remaining = serotonin_remaining
        self.error = error
        self.input_reads = input_reads if input_reads is not None else {}
        # Сообщения, которые фасады оставили хосту. Отдаются ПРИ ЛЮБОМ исходе — накопленное
        # до сбоя объясняет, почему прогон умер, и терять это значит терять диагностику
        # ровно тогда, когда она нужнее всего.
        # Записи из двух полей: `text` — наш текст, `detail` — данные скрипта. Приходят
        # парами через границу процессов, здесь собираются обратно.
        from .trace import TraceRecord as _Запись
        собранные = []
        for э in (trace or ()):
            if isinstance(э, _Запись):
                собранные.append(э)
            elif isinstance(э, (list, tuple)) and len(э) == 2:
                собранные.append(_Запись(э[0], э[1]))
            else:
                собранные.append(_Запись(str(э)))
        self.trace = собранные
        # ⚠ Что скрипт трогал: прочитано, записано, удалено, отказано. Собирается слоем
        # правил, идёт ХОСТУ — имена файлов приходят из скрипта, это вторая кучка.
        self.files_touched = files_touched or {"read": [], "written": [],
                                               "deleted": [], "denied": []}
        # Вывод скрипта целиком. Отдаётся при любом исходе — при сбое он нужнее всего.
        self.output = output or []

    def __repr__(self):
        if self.ok:
            return ("RunResult(ok=True, value=%r, serotonin_remaining=%d, input_reads=%r, "
                    "trace=%r)" % (self.value, self.serotonin_remaining, self.input_reads,
                                   self.trace))
        return ("RunResult(ok=False, error=%r, serotonin_remaining=%d, input_reads=%r, "
                "trace=%r)" % (self.error, self.serotonin_remaining, self.input_reads,
                               self.trace))


# Флаг грязного сноса — ПРОЦЕССНЫЙ, а не прогонный, и это намеренно: его читает воркер уже
# после того, как результат прогона сформирован и отправлен. Прогон к тому моменту мёртв,
# передать через него нечего.
_ГРЯЗНЫЙ_СНОС = []


def _отметить_грязный_снос(причина):
    _ГРЯЗНЫЙ_СНОС.append(причина)


def взять_грязный_снос():
    """Забрать и очистить отметки о неудавшемся сносе. Зовёт воркер после каждой задачи."""
    отметки = list(_ГРЯЗНЫЙ_СНОС)
    del _ГРЯЗНЫЙ_СНОС[:]
    return отметки


def _журнал_фс(milieu):
    """Список тронутого из слоя правил. Отдаётся ПРИ ЛЮБОМ исходе.

    ⚠ Особенно при сбое: скрипт, упавший на середине, уже успел что-то прочитать, и хосту это
    знать нужнее всего — прочитанное не вернёшь.
    """
    fs = getattr(milieu, "sfs", None)
    ядро = getattr(fs, "_core", None) if fs is not None else None
    журнал = getattr(ядро, "audit", None)
    if журнал is None:
        return None
    try:
        return журнал.snapshot()
    except Exception:                                            # noqa: BLE001
        return None


def _видимые_типы(type_registry, options):
    """Множество типов, видимых на этом прогоне. `None` — ограничения нет.

    ⚠ Ограничение включается ТОЛЬКО когда хост объявил пакеты через `facade_module`. Если
    поля нет вовсе — это старый вызов или внутрипроцессный прогон, и ломать их не наше дело:
    там видимость не ограничивается, как было.

    А вот пустой список пакетов — это НЕ «нет поля»: он читается как «объявлено ничего», и
    тогда не видно ни одного типа. Разница существенная, и от неё зависит, будет ли
    объявление пакетов значить хоть что-нибудь.
    """
    пути = (options or {}).get("facade_module")
    if пути is None:
        return None
    # ⚠ `type_registry` здесь приходит `None` на обычном пути: эвалюатор подставляет
    # процессно-глобальный реестр САМ, в конструкторе. Вернув пустое множество, мы бы скрыли
    # ВСЁ, включая объявленное, — и первая версия так и делала: все четыре проверки давали
    # «имя не определено», в том числе для объявленного пакета.
    if type_registry is None:
        from .api import _TYPE_REGISTRY as _типы
        type_registry = _типы

    from .values import DANGER_factory as _factory
    имена_пакетов = []
    for путь in ([пути] if isinstance(пути, str) else пути):
        имя = _factory.facade_name_of(путь)
        if имя:
            имена_пакетов.append(имя)
    return type_registry.types_of_libraries(имена_пакетов)


def _собрать_fs(serotonin, options):
    """Собрать файловую систему прогона: ядро из модуля плюс правила из кадра.

    ⚠ **Интерпретатор здесь только ДОСТАВЛЯЕТ.** Он не разбирает правила и не решает, что кому
    можно: берёт путь к ядру и список пар из кадра, отдаёт их в `RuledCore` и кладёт
    результат в `Milieu`. Вся логика прав живёт в файловом интерфейсе, рядом с `milieu_fs`.

    ⚠ **Не доехало — доступа НЕТ**, а не «работаем как раньше». Нет пути к ядру, нет правил,
    ядро не загрузилось, набор не собрался — возвращается `None`, и фасад упадёт на первом
    обращении. Направление отказа единственно верное, а обратное — «не разобрали,
    работаем без ограничений» — дыра, которую легко сделать по невнимательности.
    """
    путь_ядра = options.get("core_module")
    правила = options.get("fs_rules")
    if not путь_ядра or not правила:
        return None, None, None

    # Загрузчик — воркерный файл (`external-environment`): загружается лениво, только когда
    # прогону действительно нужна файловая система.
    from .values import DANGER_loader as _loader
    модуль = _loader.load_core_module(путь_ядра, serotonin)

    построить = getattr(модуль, "build_core", None)
    if not callable(построить):
        # Модуль ядра обязан объявить `build_core(base)` — как модуль фасадов объявляет типы.
        # Без этого непонятно, что именно в нём ядро.
        raise TyphonError(
            ErrorKind.HOST_SETUP, ФС_НЕ_СОБРАНА, None,
            debug="модуль ядра %s не объявляет build_core(base). Ядро создаётся этой функцией "
                  "— иначе непонятно, какой из объектов модуля является ядром" % путь_ядра)

    try:
        # ⚠ Канал передаётся ядру ПРИ СОЗДАНИИ, и это единственный способ, каким ядро может
        # спросить хозяина. Ядро, которому канал не нужен, просто не берёт параметр — поэтому
        # передаём по имени и мирно обходимся без него.
        канал = options.get("_core_channel")
        # Привязываем канал к счётчику ПРОГОНА: транспорт знает трубы, но запас известен
        # только здесь, где строится Milieu.
        if канал is not None and hasattr(канал, "bind"):
            канал.bind(serotonin)
        try:
            ядро = построить(options.get("fs_base"), channel=канал)
        except TypeError:
            # Ядро старого образца: канала не принимает. Это законно — большинству ядер он
            # не нужен, они читают диск.
            ядро = построить(options.get("fs_base"))
        обернуть = _loader.взять_слой_правил(путь_ядра)
        # Режим ссылок и список — только заданные: по умолчанию слой собирается прежним
        # вызовом, и его умолчание — `deny`.
        ссылки = {}
        if "link_mode" in options:
            ссылки["link_mode"] = options["link_mode"]
        if "link_exceptions" in options:
            ссылки["link_exceptions"] = options["link_exceptions"]
        слой = обернуть(ядро, правила, serotonin=serotonin, **ссылки)
        собрать_milieu = _loader.взять_milieu_fs(путь_ядра)
        sfs_фасадов = собрать_milieu(core=слой).sfs
        sfs_скрипта = None
        if options.get("script_files"):
            # ⚠ ФАЙЛЫ СКРИПТА — через ТОТ ЖЕ слой правил, что у фасадов: своей нормализации,
            # своих прав и своего доступа к диску у скрипта нет, обхода не появляется.
            #
            # Своя оболочка (`SafeFileSystem`) — ради организма: работа скрипта с файлами
            # обязана тратить СЕРОТОНИН ПРОГОНА, а не отдельный счётчик оболочки (иначе
            # чтение файлов шло бы мимо запаса скрипта — та самая «забыл протянуть
            # существо»). Кортизола у этой оболочки нет: прочитанное сразу становится
            # строкой языка, и его объём оплачен серотонином побайтно ДО чтения.
            from .values import DANGER_files as _файлы
            sfs_скрипта = собрать_milieu(core=слой,
                                         organism=_файлы.ОрганизмСкрипта(serotonin)).sfs
        return sfs_фасадов, sfs_скрипта, getattr(ядро, "output_part", None)
    except TyphonError:
        raise
    except Exception as e:                                       # noqa: BLE001
        raise TyphonError(
            ErrorKind.HOST_SETUP, ФС_НЕ_СОБРАНА, None,
            debug="не удалось собрать файловую систему: %s: %s" % (type(e).__name__, e))


# Что видит скрипт, если файловую систему прогона собрать не удалось: это ошибка настройки
# хоста (вид `host_setup`), подробность — в debug, и она доезжает до хозяина.
ФС_НЕ_СОБРАНА = "file access is restricted here"


# `RuledCore` и `Milieu` файлового интерфейса берёт загрузчик (`DANGER_loader.взять_слой_правил`,
# `взять_milieu_fs`): это динамический импорт по расположению ядра, то есть сторона воркера.


def _потолок_кортизола(потолок, множитель):
    """Потолок кортизола прогона с учётом множителя.

    **Множитель поднимает ОБА гормона** — и запас серотонина, и потолок
    кортизола. Поднять один без другого нельзя: скрипт с удесятерённым запасом операций
    упрётся в неизменившуюся стену памяти, и рычаг окажется наполовину сломан.

    Множитель — это осознанное «у меня 64 ГБ, разрешаю до 30»: память не растёт, растёт
    терпимость зверя.
    """
    from .cortisol import DEFAULT_CORTISOL_CAP
    основа = потолок if потолок else DEFAULT_CORTISOL_CAP
    if множитель is None or множитель <= 0:
        return int(основа)
    return max(1, int(основа * множитель))


def __run_internal(source, serotonin, inputs=None, creates=None, options=None,
                   type_registry=None, output_sink=None):
    """Внутрипроцессное ядро запуска: исходник + серотонин (+ входы) → конверт результата.

    Это БЫВШИЙ публичный `run`. Теперь он внутренний: публичная точка входа (typhon_heavy.run) по умолчанию
    гоняет код в ОТДЕЛЬНОМ процессе через пул, а этим ядром пользуется либо процесс-исполнитель, либо
    публичный run с флагом DANGER_run_in_current_process=True (текущий процесс, без рубежа изоляции).

    Шаги: завести серотонин; импортировать входы (проверка типов, клонирование изменяемого в
    наши собственные значения, стресс за структуру и за содержимое скаляров; ни одна ссылка на
    наружный изменяемый объект внутрь не попадает); разобрать и выполнить; вернуть конверт.

    Граница ошибок: наша ошибка → структурно в `error`; ЛЮБАЯ непредвиденная питоновская
    ошибка → свежая INTERNAL-ошибка Typhon (сырое исключение наружу не уходит). Остаток серотонина
    отдаётся всегда, в т.ч. при ошибке. Результат пересобирается в нативные питоновские
    типы с сохранением ссылочной топологии (from_typhon — зеркало входа: общее остаётся общим, циклы
    конечны) и отдаётся с стрессом за обход (плата за выдачу теперь есть — выдача
    делает реальную работу, аллокацию нативных копий)."""
    serotonin = Serotonin(serotonin)

    # MILIEU СОЗДАЁТСЯ ЗДЕСЬ, а не эвалюатором по умолчанию, и получает параметры прогона.
    # Иначе прогон достался бы контекст, о котором хозяин не знает: не тот потолок
    # кортизола, не тот множитель. Множитель поднимает ОБА гормона: запас
    # серотонина хозяин уже умножил на своей стороне, здесь умножается потолок кортизола.
    options = options or {}
    множитель = options.get("multiplier", 1.0)
    потолок = options.get("cortisol_cap")
    sfs_фасадов, sfs_скрипта, output_part = _собрать_fs(serotonin, options)
    milieu = _milieu.Milieu(serotonin,
                            cortisol_cap=_потолок_кортизола(потолок, множитель),
                            sfs=sfs_фасадов)

    # ⚠ ВИДИМОСТЬ ТИПОВ: разворачиваем объявленные пакеты в множество их типов.
    #
    # Объявленные пакеты — это пути из `facade_module`. Имя пакета берём у загруженного
    # фасада: `_libraries` знает «имя → его типы», а `load_facade_module` вернул имя при
    # загрузке. Ничего не объявлено — множество ПУСТОЕ, и не видно ничего.
    allowed = _видимые_типы(type_registry, options)
    # Эвалюатор строим сразу (до разбора), чтобы счётчик чтений входов был доступен даже если код упадёт.
    ev = Evaluator(serotonin, None, set(inputs) if inputs else None,
                   type_registry=type_registry, milieu=milieu, allowed_types=allowed)
    # ⚠ Куда лить печать по ходу. Ставит воркер (у него есть stderr); при внутрипроцессном
    # прогоне None — тогда вывод только копится в результате.
    ev.output_sink = output_sink
    if output_part is not None:
        from .output_parts import OutputParts
        ev.output_parts = OutputParts(ev, output_part)
    # `del` (0.10.0): по умолчанию ВКЛЮЧЁН — решение пользователя; выключается флагом запуска.
    ev.allow_del = options.get("allow_del", True)
    # ⚠ Файлы скрипта: None, когда флаг `script_files` выключен или файловой системы у
    # прогона нет. Тогда `open` и `os` для скрипта не существуют (прежний отказ).
    if sfs_скрипта is not None:
        from .values import DANGER_files as _файлы
        ev.script_fs = _файлы.ФайлыПрогона(sfs_скрипта)
    else:
        ev.script_fs = None
    # Протокол объекта (0.10.0): операциям языка нужны реестры прогона, когда операнд —
    # объект пакета. Кладутся в контекст ВПЛОТНУЮ к `try`, снимаются в его `finally`.
    from .values import DANGER_protocol as _протокол
    жетон_протокола = _протокол.установить(ev.registry, ev.type_registry, milieu)
    try:
        # ⚠ Два выданных прогону фасада, заявивших один модуль Python, — ошибка настройки
        # хоста: неясно, чей `Image` найдёт `from PIL import Image`. До старта скрипта.
        from .values import DANGER_imports as _импорт
        конфликт = _импорт.конфликт_модулей(ev.type_registry, allowed)
        if конфликт is not None:
            raise TyphonError(
                ErrorKind.HOST_SETUP, _factory.ПАКЕТ_НЕ_ЗАГРУЖЕН, None,
                debug="модуль Python %r заявлен двумя фасадами этого прогона: %s и %s. "
                      "Выдайте прогону один из них" % конфликт)
        if creates:
            # ФАБРИКА РАБОТАЕТ ДО ЗАПУСКА КОДА и до импорта входов: если хоть один тип не
            # зарегистрирован, скрипт не должен стартовать вовсе. Лучше не начать, чем
            # упасть на середине с половиной обещанных возможностей.
            созданные = _factory.create_instances(
                serotonin, creates, ev.type_registry, ev.registry, milieu)
            ev.names.update(созданные)
            # Объекты точек входа ПО ИМЕНИ ТИПА — для `import` модулей фасадов: хозяин
            # вправе назвать объект как угодно, а тип у него один.
            from .values import DANGER_handles as _хэндлы
            for объект in созданные.values():
                if _хэндлы.is_handle(объект):
                    ev._созданные_объекты.setdefault(объект._type_name, объект)
        if inputs is not None:
            memo = {}                                  # ОДНА память тождеств на все входы: общий объект,
            for name, value in inputs.items():         # пришедший в нескольких входах, остаётся общим (как и на выходе)
                ev.names[name] = convert.to_typhon(serotonin, value, memo=memo)   # проверка + клон + стресс
        # ⚠ СОЛЬ ПРОГОНА задаётся ЗДЕСЬ, по основному исходнику, ОДИН РАЗ.
        #
        # Не в `eval`/`exec`: они исполняют текст на том же языке, и пересчитай мы соль на
        # каждом — вложенный вызов сменил бы её на середине, а счётчик продолжил бы расти с
        # прежнего места. Номера начали бы повторяться.
        #
        # Повторный вызов внутри прогона игнорируется самим `set_run_salt` — здесь только
        # точка входа.
        ev.registry.set_run_salt(source)
        module = parse(serotonin, tokenize(serotonin, source), allow_del=ev.allow_del)
        value = ev.run(module)
        serotonin.check_running()
        # ⚠ Реестр экземпляров передаётся ЯВНО: в языке объект пакета представлен ХЭНДЛОМ, а
        # не самим объектом, и без реестра развернуть его не во что. Первая версия проверяла
        # `isinstance(value, TyphonCustomType)` и не срабатывала никогда — хэндл этим типом
        # не является.
        value = convert.from_typhon(serotonin, value, registry=ev.registry)
        return RunResult(True, value, serotonin.remaining, None, ev.input_reads,
                         milieu.trace_messages(), _журнал_фс(milieu), ev.output)
    except RecursionError:
        # страховка: стресс по глубине должен исчерпать серотонин раньше стены стека Python
        clean = TyphonError(ErrorKind.INTERNAL, "maximum recursion depth exceeded", None,
                            debug="слишком глубокая вложенность обхода")
        return RunResult(False, None, serotonin.remaining, clean, ev.input_reads,
                         milieu.trace_messages(), _журнал_фс(milieu), ev.output)
    except TyphonError as e:
        # Виртуальное значение нужно только гостевой раскрутке, не публичному результату.
        e.guest_value = None
        # ⚠ И ПРИ ВЫГОРАНИИ, И ПРИ ОШИБКЕ: сообщения, накопленные до сбоя, — главное, что
        # объясняет, почему прогон умер.
        return RunResult(False, None, serotonin.remaining, e, ev.input_reads,
                         milieu.trace_messages(), _журнал_фс(milieu), ev.output)
    except Exception:
        # непредвиденная питоновская ошибка не должна утечь наружу — отдаём чистую нашу
        clean = TyphonError(ErrorKind.INTERNAL, "internal error", None)
        return RunResult(False, None, serotonin.remaining, clean, ev.input_reads,
                         milieu.trace_messages(), _журнал_фс(milieu), ev.output)
    finally:
        # СНОС РЕЕСТРА — в finally, а не в успешной ветке. Владелец у всех живых объектов один,
        # это прогон, и умереть они обязаны вместе с ним при ЛЮБОМ исходе. В успешной ветке снос
        # не годится: воркер долгоживущий (`pool/worker.py::main` крутит бесконечный цикл), любой
        # сбой заворачивается в результат, и воркер спокойно берёт следующую задачу — то есть
        # живые объекты упавшего прогона дожили бы до чужого кода.
        #
        # Снос платит за каждый освобождаемый объект: уборка пропорциональна их числу, а
        # бесплатной работы не бывает. Выгорание на сносе не должно затирать
        # результат прогона — серотонин к этому моменту может быть уже исчерпан, и это норма,
        # а не повод потерять ответ.
        try:
            # release_lookup обязателен: без него снос вычеркнул бы объекты из таблицы, но
            # не позвал бы их close — и кортизол остался бы заряжен до конца процесса.
            _, сбоев = ev.registry.teardown(
                serotonin,
                ev.type_registry.release_of if ev.type_registry is not None else None)
            if сбоев:
                _отметить_грязный_снос(
                    "%d объектов не освободились" % сбоев)
        except TyphonError:
            # Выгорание НА САМОМ СНОСЕ — это не грязная уборка: объекты вычеркнуты, просто
            # серотонин кончился по дороге. Результат прогона терять из-за этого нельзя.
            pass
        except Exception as e:
            # Всё прочее — уборка не удалась, и воркер обязан узнать.
            _отметить_грязный_снос("%s: %s" % (type(e).__name__, e))
        # ⚠ ФАЙЛЫ СКРИПТА — после реестра и при ЛЮБОМ исходе. Незакрытый файл держал бы
        # дескриптор ОС в долгоживущем воркере до чужого прогона. Без платы: закрыть обязаны
        # даже на выгоревшем серотонине, и закрытие само исключений наружу не бросает.
        if ev.script_fs is not None:
            ev.script_fs.закрыть_всё()
        ev.output_parts = None
        # Реестры прогона уходят из контекста протокола — последними: снос выше ещё мог
        # печатать или сравнивать объекты.
        _протокол.снять(жетон_протокола)
        # Соль — поле реестра прогона и уходит вместе с ним: забывать её отдельно не нужно,
        # унаследовать её следующему прогону не от кого.
