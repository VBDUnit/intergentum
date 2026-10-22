# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""DANGER_set — собственный тип «множество» Typhon.

Зачем свой, а не питоновский: питоновское множество само хэширует и сравнивает элементы — без нашего
серотонина. Наше множество — ТУПАЯ ОБЁРТКА над списком уникальных элементов (как словарь — над списком
пар (ключ, значение)):
  • членство и дедупликация — перебором; каждое сравнение элементов оплачивается стрессом (через
    безопасное равенство `ops.equal`), хэширования нет вовсе;
  • порядок добавления сохраняется естественно (это даёт повторяемость);
  • элементом может быть любое сравнимое НЕизменяемое значение (скаляр, кортеж из таких) — ровно как
    ключ словаря; изменяемое (список/словарь/множество) элементом быть не может (как в Python:
    множество хранит только хэшируемое). Единая проверка — `ops.check_dict_key`;
  • поиск элемента идёт СПЕРВА по тождеству объекта, ПОТОМ по равенству — иначе элемент-NaN был бы
    недостижим (NaN != NaN), а так его достаёт тождество;
  • дедупликация кросс-типовая, как в Python: 1, 1.0 и Decimal(1) равны → останется один (первый).

Сравнение множеств — порядконезависимое и БЕЗ сортировки (она падает на смешанных типах): «равны, если
одинаковой длины и каждый элемент одного есть в другом», перебором m·n. (Операторы и сравнения пришли
отдельными шагами и живут в DANGER_ops; здесь — только сам тип, наполнение с дедупликацией, членство и обход.)

Серотонин живёт в self._serotonin (даётся при СОЗДАНИИ). Питоновские операторы (`in`, `len`, итерация,
`bool`) — НАСТОЯЩИЕ: сами списывают self._serotonin. Множество нехэшируемо (как в Python).
"""

from ..errors import TyphonError, ErrorKind
from . import DANGER_index as _index_mod


# ───────────────────────── сам тип ─────────────────────────

class TyphonSet:
    """Множество как список уникальных элементов в порядке добавления. Серотонин — в self._serotonin.

    `_index` — хеш-индекс поиска (DANGER_index), появляется только когда элементов становится
    много; хранит ПОЗИЦИИ в `_items` и на порядок добавления не влияет. `None` означает
    «индекса нет» (мелкое множество или индекс сброшен удалением) — тогда работает прежний перебор.

    ПРЯМОЙ КОНСТРУКТОР — ВНУТРЕННИЙ КИРПИЧ И НАМЕРЕННО БЕСПЛАТЕН, как `Dec.__init__`:
    плата (пол-в-единицу, копирование списка, дедуп) взимается в двери — в `new`. Кирпич
    зовут только свои модули, уже заплатившие за содержимое."""
    __slots__ = ("_serotonin", "_items", "_index")

    def __init__(self, serotonin, items=None):
        if serotonin is None or not hasattr(serotonin, "stress"):
            raise TyphonError(ErrorKind.INTERNAL,
                              "internal error", None, debug="множество создано без валидного указателя на серотонин")
        self._serotonin = serotonin
        # СЫРОЕ заполнение (без заряда и дедупа), как у словаря; дедуп/проверка — на языковом
        # пути (new / ops.make_set, через add). Прямой конструктор доверяет вызывающему.
        self._items = list(items) if items is not None else []
        self._index = None

    def __repr__(self):
        # только для отладки/сообщений тестов — не семантика языка
        return "TyphonSet(%r)" % (self._items,)

    # ===== Питоновские операторы — НАСТОЯЩИЕ; сами списывают self._serotonin. =====
    def __contains__(self, item):
        return _find(self, item) >= 0

    def __len__(self):
        self._serotonin.stress(1)
        _index_mod.size_surcharge(self._serotonin, len(self._items))
        return len(self._items)

    def __iter__(self):
        self._serotonin.stress(1)                       # пол: плата за сам шаг
        self._serotonin.stress_magnitude(len(self._items), 22)   # гейт по величине
        self._serotonin.stress(len(self._items))     # величина: столько элементов обойдём
        _index_mod.size_surcharge(self._serotonin, len(self._items))
        return iter(list(self._items))

    def __bool__(self):
        self._serotonin.stress(1)
        _index_mod.size_surcharge(self._serotonin, len(self._items))
        return len(self._items) > 0

    __hash__ = None   # множество изменяемо → нехэшируемо (как в Python)


# ───────────────────────── фабрика и длина ─────────────────────────

def new(serotonin, items=None):
    """Пустое множество или из перебираемого (с дедупликацией и проверкой допустимости элементов).
    Стресс за наполнение берёт add (через _find и check_dict_key). Конструктор TyphonSet — сырой,
    поэтому дедуп живёт здесь."""
    serotonin.stress(1)                              # пол-в-единицу: попросили создать
    s = TyphonSet(serotonin)
    if items is not None:
        for it in items:
            serotonin.stress(1)                      # пол-в-единицу: оборот платит сам, не полагаясь на add
            add(s, it)
    return s


def length(s):
    """Число элементов. Базовый стресс 1 — как у любой операции."""
    s._serotonin.stress(1)
    _index_mod.size_surcharge(s._serotonin, len(s._items))
    return len(s._items)


# ───────────────────────── поиск элемента (перебор, стресс за сравнение) ─────────────────────────

def _invalidate(s):
    """Сбросить индекс. Зовётся ВСЕМИ, кто удаляет элементы: после удаления позиции съезжают,
    и номера в бакетах перестают значить то, что значили. Перестроение оплачивается при
    следующем поиске и стоит один линейный проход — ровно столько же, сколько стоил бы один
    прежний перебор, так что удаление не дорожает."""
    s._serotonin.stress(1)                        # пол-в-единицу: сброс индекса — тоже шаг
    s._index = None


def _ensure_index(s):
    """Индекс, готовый к поиску: строится при первом обращении к достаточно крупному множеству
    и перестраивается, когда перестал быть просторным (длинные бакеты — это больше сравнений,
    то есть больше настоящей работы)."""
    serotonin = s._serotonin
    serotonin.stress(1)                           # пол-в-единицу: обращение к индексу — шаг
    index = s._index
    if index is None or index.outgrown(serotonin):
        index = _index_mod.build(serotonin, s._items)
        s._index = index
    return index


def _locate(s, item):
    """(позиция или -1, тег элемента или None). Тег отдаётся наружу, чтобы вставка не считала
    его повторно: он уже оплачен этим поиском.

    Базовый стресс 1 берётся ВСЕГДА — даже если множество пусто, элемент найден тождеством без
    единого сравнения или бакет пуст. Ниже порога работает прежний полный перебор."""
    from . import DANGER_ops as ops                  # отложенный импорт (кольцо ops↔set)
    serotonin = s._serotonin
    serotonin.stress(1)                                   # базовый стресс операции (минимум 1)
    items = s._items
    _index_mod.size_surcharge(serotonin, len(items))       # надбавка за размер: отдельный страх,
                                                           # отдельное списание, отдельный чек

    if len(items) < _index_mod.THRESHOLD:
        for i in range(len(items)):
            serotonin.stress(1)                      # самозаряд слоя per-сравнение (не полагаемся на ops.equal)
            x = items[i]
            if x is item:                            # тождество; находит и элемент-NaN
                return i, None
            if ops.equal(serotonin, item, x):             # значение-равенство, заряжает
                return i, None
        return -1, None

    index = _ensure_index(s)
    item_tag = _index_mod.tag(serotonin, item)
    for i in index.positions(serotonin, item_tag):
        serotonin.stress(1)                          # КАЖДОЕ сравнение внутри бакета оплачено, как и раньше
        x = items[i]
        if x is item:
            return i, item_tag
        if ops.equal(serotonin, item, x):
            return i, item_tag
    return -1, item_tag


def _find(s, item):
    """Индекс равного элемента: сперва по тождеству объекта (находит и элемент-NaN), потом по
    безопасному равенству `ops.equal`. Нет — вернуть -1."""
    return _locate(s, item)[0]


# ───────────────────────── наполнение и удаление ─────────────────────────

def add(s, item):
    """Добавить элемент с дедупликацией. Сперва проверяем допустимость (как ключ словаря —
    изменяемое нельзя), потом ищем равный; если равного нет — дописываем в конец."""
    from . import DANGER_ops as ops
    s._serotonin.stress(1)                       # самозаряд слоя (вставка), независимо от поиска
    ops.check_dict_key(s._serotonin, item)       # единая проверка допустимости (та же, что у ключа словаря)
    i, item_tag = _locate(s, item)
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
        s._items.append(item)
        if item_tag is not None:                 # индекс есть — новая позиция обязана в него попасть
            s._index.register(s._serotonin, item_tag, len(s._items) - 1)


def discard(s, item):
    """Удалить элемент, если он есть. Возвращает True, если удалили."""
    s._serotonin.stress(1)                       # слой платит сам, не полагаясь на _find
    i = _find(s, item)
    if i < 0:
        return False
    # `del` сдвигает весь хвост списка — работа по длине хвоста, раньше бесплатная (см.
    # тот же разбор у словаря в `pop`).
    #
    # Хвост НЕ вычисляется отдельной переменной: `len(...) - i` — это арифметика, и её
    # результат собрался бы целиком до единственной проверки (линтер поймал это на моей
    # первой попытке). Вместо вычитания платим за всю длину — итог не меньше настоящего
    # хвоста, а округлять положено В СТОРОНУ ОПАСНОСТИ.
    s._serotonin.stress(1)                          # пол: плата за сам шаг
    s._serotonin.stress_magnitude(len(s._items), 22)   # гейт по величине
    s._serotonin.stress(len(s._items))             # величина: с запасом на весь хвост
    del s._items[i]
    _invalidate(s)                               # позиции за i съехали
    return True


def contains(s, item):
    """Членство без исключений (для оператора `in` и методов)."""
    s._serotonin.stress(1)                       # слой платит сам
    return _find(s, item) >= 0


def iter_items(s):
    """Список элементов в порядке добавления. Базовый 1 + по элементу (строим список из n)."""
    s._serotonin.stress(1)                          # пол: плата за сам шаг
    s._serotonin.stress_magnitude(len(s._items), 22)   # гейт по величине
    s._serotonin.stress(len(s._items))              # величина
    _index_mod.size_surcharge(s._serotonin, len(s._items))
    return list(s._items)


def clear(s):
    """Опустошить множество."""
    s._serotonin.stress(1)
    _index_mod.size_surcharge(s._serotonin, len(s._items))
    s._items = []
    _invalidate(s)


def copy(s):
    """Мелкая копия (элементы — неизменяемые значения, проверка допустимости уже пройдена)."""
    s._serotonin.stress(1)                          # пол: плата за сам шаг
    s._serotonin.stress_magnitude(len(s._items), 22)   # гейт по величине
    s._serotonin.stress(len(s._items))              # величина
    _index_mod.size_surcharge(s._serotonin, len(s._items))
    out = TyphonSet(s._serotonin)
    # Присваивание в обход конструктора: копия списка выделяется здесь, значит здесь и
    # оплачивается (кирпич-конструктор по устройству бесплатен, см. докстроку TyphonSet).
    _index_mod.pay_for_array(s._serotonin, len(s._items))
    out._items = list(s._items)
    return out


def pop_first(s):
    """Удалить и вернуть первый элемент (в порядке добавления). Пустоту проверяет вызывающий."""
    s._serotonin.stress(1)
    _index_mod.size_surcharge(s._serotonin, len(s._items))
    # `pop(0)` сдвигает ВЕСЬ список на одну позицию — работа по всей длине, а не постоянная.
    s._serotonin.stress(max(1, len(s._items)))
    _invalidate(s)                               # удаление с начала сдвигает ВСЕ позиции
    return s._items.pop(0)
