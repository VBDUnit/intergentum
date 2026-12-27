# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
Граница значений: перевод данных снаружи внутрь и обратно.

Значения Typhon — нативные объекты Python, но НЕ любые: допустимы только целое, дробное,
Decimal, строка, байты, логическое, «ничего», список, словарь, кортеж, множество. Неизменяемое
множество (frozenset), изменяемые байты (bytearray), комплексные, любые объекты с методами — НЕ
пускаются. Проверка строгая (по точному типу,
не по подклассу), чтобы нельзя было протащить подкласс list/int со своим поведением.

to_typhon — вход: рекурсивно проверяет и ПЕРЕСОБИРАЕТ структуру (отвязывая от внешних
ссылок), списывая стресс за каждый узел (экспонента по глубине). Общие ссылки и циклы сохраняются,
включая обратные ссылки на кортеж через список или значение словаря.

from_typhon — выход: пересобирает НАШИ значения в нативные питоновские, сохраняя ссылочную
топологию (общий объект остаётся общим, циклы конечны — память по id, зеркально to_typhon), и
списывает стресс за обход (плата за выдачу). TyphonDict -> нативный dict, Dec -> decimal.Decimal.
(Сериализация в байты через границу процесса — отдельный шаг слоя 8, живёт в DANGER_serialize.)
"""

import decimal                                          # только для маршалинга выхода Dec -> Decimal

from .DANGER_decimal import Dec
from .DANGER_index import pay_for_array

from . import DANGER_ops as ops
from . import DANGER_dictionary as ddict
from . import DANGER_set as sv
from . import DANGER_lazy as _lazy
from . import DANGER_decimal as dv
from ..errors import TyphonError, ErrorKind
from ..config import depth_cost

# Пороги подобраны по типичным объёмам с запасом.
#   _ЦИФРЫ_БИТ — цифры мантиссы Decimal: потолок точности 256; порог 14 бит.
#   _ПОРЯДОК_БИТ — десятичный порядок: типично единицы, тяжело-честно сотни;
#                  порог 14 бит. Порядок приходит ИЗВНЕ через шлюз, гейт обязателен.
_ЦИФРЫ_БИТ = 14
_ПОРЯДОК_БИТ = 14



def _reject(obj):
    """Отказ шлюза. Имя ПИТОНОВСКОГО класса в текст не попадает: снаружи приходят чужие
    объекты любых классов, и называть их класс — значит рассказывать о внутреннем устройстве
    и хоста, и библиотеки. Достаточно сказать, что тип неподдерживаемый: набор допустимых
    типов закрыт и описан в документации (Typhon.md, раздел «Шлюз преобразования значений»)."""
    raise TyphonError(
        ErrorKind.TYPE,
        "unsupported type", debug="значение неподдерживаемого типа не допускается на границе языка")


class _PendingTuple:
    """A tuple can point back to itself through a mutable container.

    Register it before visiting its children. Only unfinished tuple references
    need fixups. Waiting tuples form a DAG because a real cycle must include a
    mutable object. Keep the usual traversal order, including snapshot calls.
    """
    __slots__ = ("key", "items", "missing", "links")

    def __init__(self, serotonin, memo, key, size):
        pay_for_array(serotonin, size)
        self.key = key
        self.items = [None] * size
        self.missing = 0
        self.links = []
        memo[key] = self

    def finish(self, serotonin, memo):
        serotonin.stress(1)
        if self.missing:
            return self
        ready = [self]
        while ready:
            serotonin.stress(1)
            node = ready.pop()
            pay_for_array(serotonin, len(node.items))
            result = memo[node.key] = tuple(node.items)
            for target, slot in node.links:
                serotonin.stress(1)
                if type(target) is _PendingTuple:
                    target.items[slot] = result
                    target.missing -= 1
                    if not target.missing:
                        ready.append(target)
                else:
                    target[slot] = result
        return memo[self.key]


def _slot(serotonin, value, target, slot):
    """Reserve the position now so a deferred value keeps its insertion order."""
    if type(value) is _PendingTuple:
        serotonin.stress(1)
        value.links.append((target, slot))
        if type(target) is _PendingTuple:
            target.missing += 1
        return None
    return value


def to_typhon(serotonin, native, level=0, memo=None):
    """Проверить и пересобрать пришедшее снаружи значение В НАШИ собственные (отвязав от внешних
    ссылок: снаружи объект может измениться, внутри — нет). Стресс за
    каждый УНИКАЛЬНЫЙ узел (depth_cost по глубине) + за содержимое скаляра + 1 за каждое РЕБРО к уже
    виденному узлу — итого O(уникальные узлы + рёбра), а не разворот дерева.

    Память `memo` (id внешнего объекта → его клон) сохраняет ТОПОЛОГИЮ: общий объект остаётся общим
    (тот же клон), циклы конечны — клон контейнера кладём в память ДО наполнения, и обратное ребро
    находит его уже там. Изменяемое (список, словарь) пересобирается в НОВОЕ/наш тип; кортеж — новый;
    скаляры (неизменяемые листики) возвращаются как есть — их тождество сохраняется само (тот же
    объект), а клонировать их в Python бессмысленно и невозможно. Чужой объект / frozenset / bytearray /
    функция → отказ.
    Память (memo) ключуется по тождеству объекта (id), не по значению — иначе разные объекты с
    равным содержимым склеились бы в один."""
    if memo is None:
        memo = {}                                      # свежая память на каждый верхнеуровневый импорт
    if native is None:
        serotonin.stress(depth_cost(level))
        return None
    t = type(native)
    if t is bool:                                      # скаляры-листики: возвращаем как есть
        serotonin.stress(depth_cost(level))
        return native
    if t is int:
        serotonin.stress(depth_cost(level))
        bits = native.bit_length()                     # содержимое ≈ по числу бит
        if bits:                                       # bit_length(0)=0 — за «узел» уже взят depth_cost
            serotonin.stress(bits)
        return native
    if t is float:
        serotonin.stress(depth_cost(level))
        return native
    if t is str:
        serotonin.stress(depth_cost(level))
        if native:                                     # len("")=0 — узел уже оплачен
            serotonin.stress(len(native))
        return native
    if t is bytes:                                     # неизменяемый лист-значение, как строка (без memo)
        serotonin.stress(depth_cost(level))
        if native:                                     # len(b"")=0 — узел уже оплачен
            serotonin.stress(len(native))
        return native
    if t is Dec:
        serotonin.stress(depth_cost(level))
        # значащие цифры + разрядность показателя. Показатель Dec не ограничен и снаружи мог приехать
        # огромным; берём за него bit_length (O(1)), чтобы канал входа не нарушал инвариант «получить
        # большую величину стоит по её размеру». Сам опасный X² при использовании гейтит stress_square.
        serotonin.stress(1)                                  # пол: плата за сам шаг
        serotonin.stress_magnitude(len(native.coeff), _ЦИФРЫ_БИТ)
        serotonin.stress(len(native.coeff))                  # величина: цифры мантиссы
        serotonin.stress_magnitude(native.exp, _ПОРЯДОК_БИТ)  # гейт по порядку
        serotonin.stress(native.exp.bit_length())            # величина: разряды порядка
        # Пересобираем на ТОПЛИВЕ ЗАПУСКА: операторы Dec списывают self._serotonin, а пришедший извне Dec
        # мог нести чужое (большое/общее) серотонин — тогда операции над ним шли бы мимо серотонина запуска.
        # Новый Dec с теми же полями привязывает всю последующую работу к нашему счётчику.
        return Dec(serotonin, native.kind, native.sign, native.coeff, native.exp)
    if t is decimal.Decimal:
        # настоящий питоновский Decimal на входе → наш Dec. Идёт через ЕДИНЫЙ шлюз создания make_fin
        # (округление до 256 значащих к чётному; >256 цифр на входе округляется, не отвергается).
        serotonin.stress(depth_cost(level))
        sign, digits, exp = native.as_tuple()
        if exp == "F":                                 # бесконечность
            return dv.make_inf(serotonin, sign)
        if exp in ("n", "N"):                          # тихий / сигнальный NaN
            return dv.make_nan(serotonin, sign, signaling=(exp == "N"))
        return dv.from_components(serotonin, sign, digits, exp)   # конечное: шлюз округлит и спишет содержимое
    # контейнеры (и неизвестное) — через память по тождеству
    key = id(native)
    seen = memo.get(key)
    if seen is not None:
        serotonin.stress(1)                                 # ребро к уже клонированному узлу
        return seen
    serotonin.stress(depth_cost(level))                     # первый визит узла
    deeper = level + 1
    if t is list:
        clone = []
        memo[key] = clone                              # в память ДО наполнения — ловит цикл
        for x in native:
            item = to_typhon(serotonin, x, deeper, memo)
            clone.append(_slot(serotonin, item, clone, len(clone)))
        return clone
    if t is dict:
        clone = ddict.new(serotonin)
        memo[key] = clone                              # ДО наполнения
        for k, v in native.items():
            ck = to_typhon(serotonin, k, deeper, memo)
            ops.check_dict_key(serotonin, ck)
            item = to_typhon(serotonin, v, deeper, memo)
            ddict.__safe__set__(clone, ck, _slot(serotonin, item, clone, ck))
        return clone
    if t is set:
        clone = sv.new(serotonin)
        memo[key] = clone                              # ДО наполнения (тот же set-объект мог встретиться выше)
        for x in native:
            sv.add(clone, to_typhon(serotonin, x, deeper, memo))   # add сам проверит допустимость элемента
        return clone
    if t is tuple:
        pending = _PendingTuple(serotonin, memo, key, len(native))
        for i, x in enumerate(native):
            item = to_typhon(serotonin, x, deeper, memo)
            pending.items[i] = _slot(serotonin, item, pending, i)
        return pending.finish(serotonin, memo)
    _reject(native)


def valid_extension(text):
    return (type(text) is str and 0 < len(text) <= 64 and text.isascii()
            and all(c.isalnum() or c in "_+-" for c in text))


def valid_binary_snapshot(value):
    if type(value) is not tuple or len(value) != 3:
        return False
    data, mime, ext = value
    return (type(data) is bytes and type(mime) is str and 2 < len(mime) <= 255
            and mime.isascii() and mime.count("/") == 1 and not mime.startswith("/")
            and not mime.endswith("/") and all(c.isalnum() or c in "/!#$&^_.+-" for c in mime)
            and valid_extension(ext))


NO_SNAPSHOT = object()


def snapshot(serotonin, value, registry, *, for_output=False, level=0):
    """Общая граница снимка. Никаких решений о ленте, путях или типах пакетов."""
    from . import DANGER_calls as calls
    export = snapshot_exporter(serotonin, value, registry)
    if export is None:
        return NO_SNAPSHOT
    name = value._видимое
    result = calls._вызвать_и_проверить(
        serotonin, name, "TYPHON_RETURNABLE", False, export,
        keep_refusal=for_output, check_refusal_payment=True, level=level)
    serotonin.stress(depth_cost(level))
    # Байты неизменяемы. Платит получатель по своему каналу. Рассматривать
    # метаданные можно только у корня явно разрешённого снимка.
    if type(result) is bytes:
        return result
    if type(result) is tuple and result and type(result[0]) is bytes:
        if valid_binary_snapshot(result):
            return result
    else:
        try:
            # Шлюз проверяет точные типы, ключи, циклы и вложенность. Отделяем
            # изменяемые данные фасада до освобождения реестра. Двоичные файлы
            # и их содержимое этим путём не обходятся.
            checked = to_typhon(serotonin, result, level)
            if for_output:
                return checked
            return from_typhon(serotonin, checked, level)
        except TyphonError as error:
            serotonin.check_running()
            if error.kind not in (ErrorKind.TYPE, ErrorKind.VALUE):
                raise
    error = calls._фасад_сломан(name, "TYPHON_RETURNABLE", "invalid snapshot or media metadata")
    serotonin.mark_terminal(error)
    raise error


def snapshot_exporter(serotonin, value, registry):
    """Resolve the live object before looking up its type's explicit opt-in."""
    serotonin.stress(1)
    if registry is None:
        raise TyphonError(ErrorKind.TYPE, "cannot return this object here",
                          debug="объект пакета нельзя вернуть: нет реестра, чтобы его развернуть")
    obj, _name = registry.resolve(serotonin, registry.номер_своего(value))
    export = getattr(type(obj), "TYPHON_RETURNABLE", None)
    if export is None:
        return None
    return lambda: export(obj, serotonin)


def program_value(organism, value, registry, *, level=0):
    """Retain the files already collected while subsequent exporters are running."""
    held = 0

    def retain(size):
        nonlocal held
        organism.charge(size)
        held += size

    try:
        return from_typhon(organism.serotonin, value, level=level, registry=registry, retain=retain)
    finally:
        # The program value now belongs to the host (or the run failed).
        if held:
            organism.release(held)


def from_typhon(serotonin, value, level=0, memo=None, registry=None, retain=None):
    """Пересобрать наше значение в нативное питоновское для выдачи наружу — ЗЕРКАЛО to_typhon.

    Сохраняет ссылочную топологию: общий объект остаётся общим (тот же клон), циклы конечны —
    клон контейнера кладём в память ДО наполнения, обратное ребро находит его уже там. Стресс за
    выдачу: за каждый УНИКАЛЬНЫЙ узел (depth_cost по глубине) + содержимое скаляра + 1 за РЕБРО к
    уже виденному узлу — итого O(уникальные узлы + рёбра), не разворот. Допустимые типы пересобираются,
    чужое отвергается.

    TyphonDict -> нативный dict; список/кортеж -> новые нативные; Dec -> decimal.Decimal; скаляры ->
    как есть (их тождество сохраняется само, клонировать неизменяемый листик незачем).
    Память (memo) ключуется по тождеству объекта (id), не по значению — иначе разные объекты с
    равным содержимым склеились бы в один.
    """
    from .DANGER_exceptions import ExceptionValue
    if isinstance(value, ExceptionValue):
        serotonin.stress(1)
        raise TyphonError(ErrorKind.TYPE,
                          "exception objects cannot leave the script; return str(e) or safe e.args data")
    if memo is None:
        memo = {}                                      # свежая память на каждую верхнеуровневую выдачу
    if value is None:
        serotonin.stress(depth_cost(level))
        return None
    t = type(value)
    if t is bool:                                      # скаляры-листики: как есть
        serotonin.stress(depth_cost(level))
        return value
    if t is int:
        serotonin.stress(depth_cost(level))
        bits = value.bit_length()                      # содержимое ≈ по числу бит
        if bits:
            serotonin.stress(bits)
        return value
    if t is float:
        serotonin.stress(depth_cost(level))
        return value
    if t is str:
        serotonin.stress(depth_cost(level))
        if value:
            serotonin.stress(len(value))
        return value
    if t is bytes:                                     # неизменяемый лист-значение, как строка (без memo)
        serotonin.stress(depth_cost(level))
        if value:
            serotonin.stress(len(value))
        return value
    if t is Dec:
        serotonin.stress(depth_cost(level))
        serotonin.stress(1)                                  # пол: плата за сам шаг
        serotonin.stress_magnitude(len(value.coeff), _ЦИФРЫ_БИТ)
        serotonin.stress(len(value.coeff))                   # величина: цифры мантиссы
        serotonin.stress_magnitude(value.exp, _ПОРЯДОК_БИТ)   # гейт по порядку
        serotonin.stress(value.exp.bit_length())             # величина: разряды порядка
        return decimal.Decimal(value.as_tuple())       # наша Dec -> питоновский Decimal
    # контейнеры (и неизвестное) — через память по тождеству
    key = id(value)
    seen = memo.get(key, NO_SNAPSHOT)
    if seen is not NO_SNAPSHOT:
        serotonin.stress(1)                                 # ребро к уже собранному узлу
        return seen
    serotonin.stress(depth_cost(level))                     # первый визит узла
    deeper = level + 1
    if t is list:
        clone = []
        memo[key] = clone                              # в память ДО наполнения — ловит цикл/общий объект
        for x in value:
            item = from_typhon(serotonin, x, deeper, memo, registry, retain)
            clone.append(_slot(serotonin, item, clone, len(clone)))
        return clone
    if t is ddict.TyphonDict:
        clone = {}
        memo[key] = clone                              # ДО наполнения
        for k, v in ddict.iter_pairs(value):
            nk = from_typhon(serotonin, k, deeper, memo, registry, retain)
            item = from_typhon(serotonin, v, deeper, memo, registry, retain)
            clone[nk] = _slot(serotonin, item, clone, nk)
        return clone
    if t is sv.TyphonSet:
        clone = set()
        memo[key] = clone                              # ДО наполнения (тот же TyphonSet мог встретиться выше)
        for x in sv.iter_items(value):
            clone.add(from_typhon(serotonin, x, deeper, memo, registry, retain))
        return clone
    if t is tuple:
        pending = _PendingTuple(serotonin, memo, key, len(value))
        for i, x in enumerate(value):
            item = from_typhon(serotonin, x, deeper, memo, registry, retain)
            pending.items[i] = _slot(serotonin, item, pending, i)
        return pending.finish(serotonin, memo)
    if isinstance(value, _lazy.LazySeq):
        # ленивое (range/enumerate/zip/reversed) — это рецепт, не данные. На выдачу наружу
        # МАТЕРИАЛИЗУЕМ в нативный список: iter_elements берёт стресс поэлементно, поэтому огромная
        # ленивая последовательность как результат честно умирает BURNOUT (миллиард даром не выдашь).
        clone = []
        memo[key] = clone                              # на случай ссылки на тот же ленивый объект
        for x in ops.iter_elements(serotonin, value):
            item = from_typhon(serotonin, x, deeper, memo, registry, retain)
            clone.append(_slot(serotonin, item, clone, len(clone)))
        return clone
    from . import DANGER_regex as _re      # лениво — иначе кольцо импорта (regex → convert недопустим)
    if isinstance(value, _re.Match):
        # Match уезжает наружу СНИМКОМ-данными (родной re.Match руками не собрать — он закрыт).
        # depth_cost(level) уже списан выше; контент — внутри match_export. Pattern/ReModule
        # сюда не попадают — для них ниже честный отказ (наружу не отдаём).
        snap = _re.match_export(serotonin, value)
        memo[key] = snap                   # тождество: один Match → один словарь (как у контейнеров)
        return snap

    # ⚠ ТИП НАРУЖУ ЕДЕТ СТРОКОЙ С ПРЕФИКСОМ: `int` → `"typhon_int"`.
    #
    # Отдать объект нельзя — снаружи он был бы чужим классом, а шлюз рвёт ссылки на всё
    # внутреннее. Отдать голое `"int"` тоже нельзя: хост не отличил бы тип от обычной
    # строки `"int"`, которую скрипт вернул намеренно.
    #
    # Префикс делает форму распознаваемой, не заводя нового типа на границе: это по-
    # прежнему строка, и хост разбирает её тем же кодом, что и остальные значения.
    # Обратной дороги нет: хост не может подсунуть скрипту тип, которого тот не
    # создавал, — и это осознанно.
    from . import DANGER_types as _типы
    if _типы.это_тип(value):
        serotonin.stress(depth_cost(level))
        строка = _типы.для_перевозки(value)
        serotonin.stress(len(строка))
        memo[key] = строка
        return строка

    # ⚠ ОБЪЕКТ ПАКЕТА наружу — но только если тип это РАЗРЕШИЛ.
    #
    # Умолчание закрытое: объекты пакетов наружу НЕ выходят. Причина не в осторожности, а в
    # устройстве: за объектом стоит живой ресурс воркера — открытый файл, буфер картинки,
    # соединение. Воркер завершится, ресурс исчезнет, а у вызывающего останется ссылка на
    # пустоту.
    #
    # Разрешение даётся типом через `TYPHON_RETURNABLE`, и это осознанное действие автора
    # пакета: он один знает, переживёт ли его объект границу процессов. Хост при этом
    # получает не сам объект, а СНИМОК — то же решение, что для `Match` выше, и по той же
    # причине.
    from . import DANGER_handles as _handles
    if _handles.is_handle(value):
        снимок = snapshot(serotonin, value, registry, level=level)
        if снимок is NO_SNAPSHOT:
            raise TyphonError(
                ErrorKind.TYPE,
                # ⚠ Текст для СКРИПТА: без слова «воркер». Причина названа честно: объект
                # живёт только пока идёт прогон, и это правда, которую автору скрипта
                # полезно понимать.
                #
                # Совет про `TYPHON_RETURNABLE` оставлен: он адресован автору ФАСАДА, а тот
                # читает те же отказы, когда отлаживает свой пакет.
                # ⚠ 0.11.0: имя — ВИДИМОЕ из капсулы (у модуля — `module`), не имя класса:
                # класс модуля внутренний и скрипту не показывается.
                "an object of type %s cannot be returned here: it lives only while the "
                "run lasts. Return its data instead -- bytes, numbers, or text."
                % value._видимое,
                debug="объект пакета не возвращается: автор фасада может объявить "
                      "TYPHON_RETURNABLE на типе, чтобы отдавать снимок")
        if retain is not None:
            if type(снимок) is bytes:
                retain(len(снимок))
            elif type(снимок) is tuple and снимок and type(снимок[0]) is bytes:
                retain(len(снимок[0]))
        memo[key] = снимок
        return снимок

    _reject(value)
