# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""DANGER_dictionary — собственный тип «словарь» Typhon.

Зачем свой, а не питоновский: питоновский словарь сам хэширует и сравнивает ключи — без нашего
серотонина. Наш словарь — ТУПАЯ ОБЁРТКА над списком пар (ключ, значение):
  • поиск и вставка — перебором; каждое сравнение ключей оплачивается стрессом (через безопасное
    равенство `ops.equal`), хэширования нет вовсе;
  • порядок вставки сохраняется естественно (это даёт повторяемость);
  • ключом может быть любое сравнимое значение, включая Decimal и кортежи с ним; изменяемое
    (список/словарь) ключом быть не может;
  • поиск ключа идёт СПЕРВА по тождеству объекта, ПОТОМ по равенству — иначе ключ-NaN был бы
    недостижим (NaN != NaN), а так его достаёт тождество.

Серотонин живёт в self._serotonin (даётся при СОЗДАНИИ словаря). Питоновские операторы словаря
(`==`, `[]`, `in`, `len`, итерация, `bool`) — НАСТОЯЩИЕ: сами списывают self._serotonin, их можно звать
откуда угодно, они всегда оплачены. Словарь нехэшируем (как в Python). Серотонин указывается только
в конструкторе.
"""

from ..errors import TyphonError, ErrorKind
from . import DANGER_index as _index_mod


# ───────────────────────── сам тип ─────────────────────────

class TyphonDict:
    """Словарь как список пар. Внутреннее хранилище — список кортежей (ключ, значение) в порядке
    вставки. Серотонин — в self._serotonin (даётся в конструкторе).

    ПРЯМОЙ КОНСТРУКТОР — ВНУТРЕННИЙ КИРПИЧ И НАМЕРЕННО БЕСПЛАТЕН, ровно как `Dec.__init__`
    в DANGER_decimal: создавать словарь на языковом пути полагается через `new`, и плата
    (пол-в-единицу, копирование списка пар, надбавка за размер) взимается ТАМ. Кирпич зовут
    только свои модули (ops, convert, serialize, methods), и они уже заплатили за содержимое
    до вызова — второй раз брать не за что.

    Это не забывчивость, а принятое в проекте разделение «кирпич и дверь». У Decimal оно
    записано в докстроке `Dec`; здесь оно раньше подразумевалось молча, отчего однажды было
    принято за пропуск и чуть не исправлено «починкой» кирпича.

    `_index` — хеш-индекс поиска (DANGER_index), появляется только когда пар становится много;
    он хранит ПОЗИЦИИ в `_pairs` и на порядок вставки не влияет. `None` означает «индекса нет»
    (мелкий словарь или индекс сброшен удалением) — тогда поиск идёт прежним перебором."""
    __slots__ = ("_serotonin", "_pairs", "_index")

    def __init__(self, serotonin, pairs=None):
        if serotonin is None or not hasattr(serotonin, "stress"):
            raise TyphonError(ErrorKind.INTERNAL,
                              "internal error", None, debug="словарь создан без валидного указателя на серотонин")
        self._serotonin = serotonin
        # список кортежей (key, value); при обновлении значения кортеж заменяется целиком
        self._pairs = list(pairs) if pairs is not None else []
        self._index = None

    def __repr__(self):
        # только для отладки/сообщений тестов — не семантика языка, ключи/значения не сравниваются
        return "TyphonDict(%r)" % (self._pairs,)

    # ===== Питоновские операторы — НАСТОЯЩИЕ; сами списывают self._serotonin. =====
    def __eq__(self, other):
        return __safe__eq__(self, other)

    def __ne__(self, other):
        return not __safe__eq__(self, other)

    def __contains__(self, key):
        return __safe__contains__(self, key)

    def __getitem__(self, key):
        return __safe__get__(self, key)

    def __setitem__(self, key, value):
        __safe__set__(self, key, value)

    def __len__(self):
        self._serotonin.stress(1)
        _index_mod.size_surcharge(self._serotonin, len(self._pairs))
        return len(self._pairs)

    def __iter__(self):
        self._serotonin.stress(1)                       # пол: плата за сам шаг
        self._serotonin.stress_magnitude(len(self._pairs), 22)   # гейт по величине
        self._serotonin.stress(len(self._pairs))     # величина: столько элементов обойдём
        _index_mod.size_surcharge(self._serotonin, len(self._pairs))
        return iter([k for k, _ in self._pairs])

    def __bool__(self):
        self._serotonin.stress(1)
        _index_mod.size_surcharge(self._serotonin, len(self._pairs))
        return len(self._pairs) > 0

    __hash__ = None   # словарь изменяем → нехэшируем (как в Python)


# ───────────────────────── фабрика и длина ─────────────────────────

def new(serotonin, pairs=None):
    """Пустой словарь или из готового списка пар (key, value).

    ЭТО ДВЕРЬ, и платят здесь — как `make_fin` у Decimal, а не в кирпиче-конструкторе.
    Лестница (каждое слагаемое — отдельное списание, складывать их заранее нельзя):

        1                     за то, что попросили создать (пол-в-единицу)
        копирование списка    `list(pairs)` в конструкторе выделит
                              новый список длиной с исходный — платим за выделение
        надбавка за размер    отдельный страх поверх (DANGER_index)

    Стресс за СОДЕРЖИМОЕ (ключи и значения) списывают create/set на уровне ops — здесь
    платим только за сам каркас и за копирование."""
    serotonin.stress(1)                                      # пол-в-единицу: попросили создать
    if pairs is not None:
        _index_mod.pay_for_array(serotonin, len(pairs))      # копирование list(pairs) в конструкторе
        _index_mod.size_surcharge(serotonin, len(pairs))     # надбавка за размер (см. DANGER_index)
    return TyphonDict(serotonin, pairs)


def shallow_copy(d):
    """The pair tuples are immutable. Replacements belong to the new pair array."""
    d._serotonin.stress(1)
    return new(d._serotonin, d._pairs)


def length(d):
    """Число пар. Базовый стресс 1 — как у любой операции (меньше 1 стресса не бывает)."""
    d._serotonin.stress(1)
    _index_mod.size_surcharge(d._serotonin, len(d._pairs))
    return len(d._pairs)


# ───────────────────────── поиск ключа (перебор, стресс за сравнение) ─────────────────────────

def _invalidate(d):
    """Сбросить индекс. Зовётся ВСЕМИ, кто удаляет пары: после удаления позиции в хранилище
    съезжают, и хранимые в бакетах номера перестают значить то, что значили. Перестроение
    оплачивается при следующем поиске и стоит один линейный проход — ровно столько же, сколько
    стоил бы один прежний перебор, так что удаление не дорожает."""
    d._serotonin.stress(1)                        # пол-в-единицу: сброс индекса — тоже шаг
    d._index = None


def _ensure_index(d):
    """Индекс, готовый к поиску. Строится при первом обращении к достаточно крупному словарю и
    перестраивается, когда перестал быть просторным (иначе бакеты удлиняются, и вместе с ними
    растёт число сравнений — то есть настоящая работа)."""
    serotonin = d._serotonin
    serotonin.stress(1)                           # пол-в-единицу: обращение к индексу — шаг
    index = d._index
    if index is None or index.outgrown(serotonin):
        # Включение `[pair[0] for pair in ...]` — ОТДЕЛЬНОЕ выделение списка длиной с
        # хранилище, сверх того, что потом спишет build. Раньше оно проходило бесплатно.
        _index_mod.pay_for_array(serotonin, len(d._pairs))
        ключи = []
        for пара in d._pairs:
            serotonin.stress(1)                   # пол-в-единицу: оборот платит сам
            ключи.append(пара[0])
        index = _index_mod.build(serotonin, ключи)
        d._index = index
    return index


def _locate(d, key):
    """(позиция или -1, тег ключа или None). Тег отдаётся наружу, чтобы вставка не считала его
    повторно: он уже оплачен этим поиском.

    Базовый стресс 1 берётся ВСЕГДА — даже если словарь пуст, ключ найден тождеством без единого
    сравнения или бакет оказался пустым. Ниже порога работает прежний полный перебор, поэтому
    мелкий словарь не платит за инфраструктуру индекса и стоит ровно столько же, сколько стоил."""
    from . import DANGER_ops as ops                  # отложенный импорт (кольцо ops↔dictionary)
    serotonin = d._serotonin
    serotonin.stress(1)                                   # базовый стресс операции (минимум 1)
    pairs = d._pairs
    _index_mod.size_surcharge(serotonin, len(pairs))       # надбавка за размер: отдельный страх,
                                                          # отдельное списание, отдельный чек

    if len(pairs) < _index_mod.THRESHOLD:
        for i in range(len(pairs)):
            serotonin.stress(1)                      # самозаряд слоя per-сравнение (не полагаемся на ops.equal)
            k = pairs[i][0]
            if k is key:                             # тождество; находит и ключ-NaN
                return i, None
            if ops.equal(serotonin, key, k):              # значение-равенство, заряжает (Dec → __safe__eq__)
                return i, None
        return -1, None

    index = _ensure_index(d)
    key_tag = _index_mod.tag(serotonin, key)
    for i in index.positions(serotonin, key_tag):
        serotonin.stress(1)                          # КАЖДОЕ сравнение внутри бакета оплачено, как и раньше
        k = pairs[i][0]
        if k is key:
            return i, key_tag
        if ops.equal(serotonin, key, k):
            return i, key_tag
    return -1, key_tag


def _find(d, key):
    """Индекс пары, чей ключ равен `key`: сперва по тождеству объекта (находит и ключ-NaN), потом по
    безопасному равенству `ops.equal`. Нет — вернуть -1."""
    return _locate(d, key)[0]


# ───────────────────────── безопасные операторы (зовёт интерпретатор) ─────────────────────────

def __safe__get__(d, key):
    d._serotonin.stress(1)                    # слой платит сам, не полагаясь на _find
    i = _find(d, key)
    if i < 0:
        raise TyphonError(ErrorKind.KEY, "key not found", guest_type="KeyError")
    return d._pairs[i][1]


def __safe__set__(d, key, value):
    d._serotonin.stress(1)                    # самозаряд слоя (вставка), независимо от поиска
    i, key_tag = _locate(d, key)
    if i < 0:
        # ПОЧЕМУ ЗДЕСЬ НЕ ЗАРЯД ПО ДЛИНЕ. Первая попытка списывала `len(...)` перед каждым
        # append — «список может перевыделиться, значит платим за его длину». Замер показал,
        # что это возвращает квадратику, которую убирала фаза 1: построение 400 ключей
        # подорожало втрое, а предел словаря при запасе по умолчанию рухнул бы с 5.3 млн до
        # 3162 ключей. Это и есть то, чего защита избегает, — душить честного из-за плохой формулы.
        #
        # Правильная прикидка: питоновский список перевыделяется геометрически,
        # поэтому суммарная работа копирования за N добавлений линейна, а не квадратична.
        # Заряд по длине КАЖДЫЙ раз — это плата за худший случай на каждом шаге, то есть
        # неверная модель опасности, а не «округление в сторону опасности».
        #
        # Сам шаг оплачен полом-в-единицу вызывающего, рост коллекции — надбавкой за размер
        # (size_surcharge), а копирование при перевыделении вложено в линейную цену.
        # Complete metered registration before publishing the new pair.
        if key_tag is not None:
            d._index.register(d._serotonin, key_tag, len(d._pairs))
        d._pairs.append((key, value))
    else:
        d._pairs[i] = (d._pairs[i][0], value)            # позиция не меняется → индекс остаётся верным


def __safe__contains__(d, key):
    d._serotonin.stress(1)                    # слой платит сам
    return _find(d, key) >= 0


def lookup(d, key):
    """(найдено?, значение) без исключения. Для равенства словарей и метода get/pop."""
    d._serotonin.stress(1)                    # слой платит сам
    i = _find(d, key)
    if i < 0:
        return (False, None)
    return (True, d._pairs[i][1])


def pop(d, key):
    """(найдено?, значение); если найдено — удаляет пару."""
    i = _find(d, key)
    if i < 0:
        return (False, None)
    value = d._pairs[i][1]
    # `del` сдвигает ВЕСЬ хвост списка на одну позицию — это работа, пропорциональная
    # длине хвоста, и раньше она проходила бесплатно. Типично удаляют единицы ключей из небольшого словаря;
    # разбор большого словаря по одному ключу становится квадратичным по стрессу — ровно
    # таким, каков он по работе.
    #
    # Хвост НЕ вычисляется отдельной переменной: `len(...) - i` — это арифметика, и её
    # результат собрался бы целиком до единственной проверки (линтер поймал это на моей
    # первой попытке). Вместо вычитания платим за всю длину — итог не меньше настоящего
    # хвоста, а округлять положено В СТОРОНУ ОПАСНОСТИ.
    d._serotonin.stress(1)                          # пол: плата за сам шаг
    d._serotonin.stress_magnitude(len(d._pairs), 22)   # гейт по величине
    d._serotonin.stress(len(d._pairs))             # величина: с запасом на весь хвост
    del d._pairs[i]
    _invalidate(d)                            # позиции за i съехали
    return (True, value)


def popitem(d):
    """(непусто?, (ключ, значение)); удаляет и возвращает ПОСЛЕДНЮЮ пару (LIFO, как dict.popitem 3.7+)."""
    d._serotonin.stress(1)                    # пол-в-единицу: попросили
    _index_mod.size_surcharge(d._serotonin, len(d._pairs))
    if not d._pairs:
        return (False, None)
    k, v = d._pairs.pop()
    _invalidate(d)
    return (True, (k, v))


def clear(d):
    d._serotonin.stress(1)
    _index_mod.size_surcharge(d._serotonin, len(d._pairs))
    d._pairs = []
    _invalidate(d)


def iter_keys(d):
    d._serotonin.stress(1)                          # пол: плата за сам шаг
    d._serotonin.stress_magnitude(len(d._pairs), 22)   # гейт по величине
    d._serotonin.stress(len(d._pairs))              # величина                # базовый 1 + по элементу (строим список из n)
    _index_mod.size_surcharge(d._serotonin, len(d._pairs))
    return [k for k, _ in d._pairs]


def iter_values(d):
    d._serotonin.stress(1)                          # пол: плата за сам шаг
    d._serotonin.stress_magnitude(len(d._pairs), 22)   # гейт по величине
    d._serotonin.stress(len(d._pairs))              # величина
    _index_mod.size_surcharge(d._serotonin, len(d._pairs))
    return [v for _, v in d._pairs]


def iter_pairs(d):
    d._serotonin.stress(1)                          # пол: плата за сам шаг
    d._serotonin.stress_magnitude(len(d._pairs), 22)   # гейт по величине
    d._serotonin.stress(len(d._pairs))              # величина
    _index_mod.size_surcharge(d._serotonin, len(d._pairs))
    return [(k, v) for k, v in d._pairs]


def __safe__eq__(a, b):
    """Равенство словарей: оба TyphonDict, одинаковой длины, и для каждого ключа из a в b есть
    равный ключ с равным (глубоко) значением. Сравнения — через ops.equal (под стресс). Делегируем
    в ops.equal, чтобы единая логика равенства жила в одном месте (там же обход по уровням)."""
    if not (isinstance(a, TyphonDict) and isinstance(b, TyphonDict)):
        return False
    a._serotonin.stress(1)                    # пол-в-единицу: попросили сравнить
    _index_mod.size_surcharge(a._serotonin, len(a._pairs))
    from . import DANGER_ops as ops
    return ops.equal(a._serotonin, a, b)
