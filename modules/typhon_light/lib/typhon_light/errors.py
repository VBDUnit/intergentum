# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
Слой 1 — ошибки.

Единый тип ошибки Typhon с тремя полями: вид (kind), текст (message), позиция (position).
Устройство такое: внутри библиотеки всё бросает этот один тип; на границе он
перехватывается и отдаётся как структурированный результат; любая неожиданная питоновская
ошибка тоже заворачивается в этот тип (вид «внутренняя»). Питоновская диагностика наружу
не уходит никогда.
"""

from collections import namedtuple

# Позиция в исходном тексте: номер строки и столбца (с 1). None — когда позиция неизвестна
# (например, у серотонина исходника нет). Лексер и парсер её проставляют.
Position = namedtuple("Position", ["line", "column"])


class ErrorKind:
    """Виды ошибок (см. раздел «Виды ошибок» в Typhon.md)."""
    BURNOUT = "burnout"   # серотонин исчерпан
    INTERNAL = "internal"         # неожиданная ошибка в самой библиотеке (заворачивается на границе)
    TYPE = "type"                 # операция к несовместимым типам
    VALUE = "value"               # недопустимое значение (например, неверный ключ словаря)
    NAME = "name"                 # обращение к необъявленному имени (слой 5)
    INDEX = "index"               # выход за границы списка / кортежа / строки
    KEY = "key"                   # нет такого ключа в словаре
    ZERO_DIVISION = "zero_division"  # деление на ноль
    SYNTAX = "syntax"             # ошибка разбора (лексер/парсер): кривой текст программы
    # Слой 8 (исполнение в отдельном процессе): эти виды рождаются не в гостевом коде, а в
    # обвязке над процессом-исполнителем.
    WORKER_CRASHED = "worker_crashed"          # исполнитель неожиданно погиб (крах рантайма, нехватка памяти ОС)
    TIMEOUT = "timeout"                         # исполнитель снят по сторожу (превышено отведённое время)
    PROTOCOL_VIOLATION = "protocol_violation"   # исполнитель прислал невозможное — признак порчи или атаки

    # ── Расхождение с Python ──
    #
    # Автор написал ПРАВИЛЬНЫЙ питоновский код, и он здесь не работает. Это не то же самое,
    # что ошибка: в Python оно бы отработало, и виноват не автор, а различие языков.
    #
    # Отдельный вид нужен ХОСТУ, а не нам. Он накапливает опыт конкретного агента: какие
    # расхождения тот уже цеплял, — и дописывает персональную памятку в следующий ответ.
    # Разбирать текст сообщения строкой для этого нельзя: текст правится, а накопленный
    # опыт при правке формулировки терять недопустимо.
    #
    # ГРАНИЦА: помечается только то, что верно в Python. Опечатка в имени, деление на ноль,
    # выход за границы списка — обычные ошибки, они неверны и в Python тоже.
    PYTHON_MISMATCH = "python_mismatch"


class TyphonError(ValueError):
    """Единственный тип ошибки Typhon.

    Наследует `ValueError`, чтобы вызывающий мог поймать её, не импортируя библиотеку: модуль,
    которому регулярку агента отдают через чужие функции, пишет `except ValueError` и читает
    `.kind` и `.message`. По смыслу почти все виды — про переданное значение (битый шаблон,
    слишком тяжёлая для этих данных работа). Внутри библиотеки обработчики `except ValueError`
    обёрнуты только вокруг вызовов самого Python — проверено, что ни один из них не ловит нашу
    ошибку (выгорание не превращается в «неверное значение»).

    kind     — вид ошибки (одна из строк ErrorKind);
    message  — PUBLIC-текст: его видит АГЕНТ. Английский, в стиле Python, без внутренних
               понятий. Обязателен всегда;
    debug    — текст для НАС: любой язык, любые внутренние понятия. Если не задан, его роль
               играет public. ⚠ ОБЯЗАТЕЛЕН по смыслу там, где public огрубляет правду —
               иначе для отладки остаётся только неправда;
    position — Position или None;
    mismatch — при kind == PYTHON_MISMATCH: короткий устойчивый признак того, ЧЕГО именно
               не хватило («lambda», «import», «func-as-value»). Иначе None.

    Про `mismatch` отдельно. Он попадёт в чужие журналы и в чужую логику, поэтому:

      * ЛАТИНИЦЕЙ и коротко — хост будет им ключевать;
      * УСТОЙЧИВЫЙ — переименование сломает накопленный у хоста опыт агента;
      * НЕ текст сообщения — текст правится, признак нет, в этом весь смысл.

    Одного вида мало: без признака персональная памятка выродилась бы в одну строку «ты
    путаешь Python и Typhon», одинаковую для всех агентов и потому бесполезную.

    ⚠ ПРО ДВА ТЕКСТА. Сокрытие держится не на аккуратности перевода, а на СТРУКТУРЕ: `debug`
    физически не кладётся в кадр результата (`pool/message._error_to_repr` берёт `message`),
    поэтому агенту он недоступен не по обещанию текста, а потому что до него не доезжает.
    Перепутать «видит агент» и «видим мы» нельзя — это разные поля с разной судьбой.

    `str(ошибки)` печатает PUBLIC, не debug: иначе `str` стал бы вторым каналом к агенту,
    который пришлось бы стеречь отдельно.
    """

    def __init__(self, kind, message, position=None, mismatch=None, debug=None, *, guest_type=None):
        if not isinstance(kind, str) or not kind:
            raise ValueError("вид ошибки должен быть непустой строкой")
        if not isinstance(message, str):
            raise ValueError("текст ошибки должен быть строкой")
        if position is not None and not isinstance(position, Position):
            raise ValueError("позиция должна быть Position или None")
        if debug is not None and not isinstance(debug, str):
            raise ValueError("отладочный текст ошибки должен быть строкой")
        if mismatch is not None:
            if not isinstance(mismatch, str) or not mismatch:
                raise ValueError("признак расхождения должен быть непустой строкой")
            if kind != ErrorKind.PYTHON_MISMATCH:
                raise ValueError("признак расхождения ставится только к python_mismatch")
        from .exception_catalog import PARENTS, GUEST_ERROR_KINDS
        if guest_type is not None:
            if (not isinstance(guest_type, str) or guest_type not in PARENTS
                    or kind not in GUEST_ERROR_KINDS or mismatch is not None):
                raise ValueError("invalid guest exception classification")
        self.guest_value = None  # только виртуальное значение; не сериализуется
        self.guest_type = guest_type
        self.guest_message = message  # public без позиции; никогда не debug
        self.kind = kind
        # ⚠ ПОЗИЦИЯ ВПИСЫВАЕТСЯ В ТЕКСТ СРАЗУ, а не остаётся отдельным полем.
        #
        # Она и раньше лежала в объекте — и в `str(ошибки)`, — но НЕ в `.message`, а читают
        # именно его: и скрипт, и хост, и наши же тесты. Для синтаксической ошибки позиция
        # это главное, что нужно; без неё автор ищет строку глазами по всему скрипту.
        #
        # Вписывать при чтении (через свойство) было первой попыткой — и она не годится:
        # тогда каждое место, где берут `.message`, обязано помнить про позицию, и однажды
        # забудут. Здесь это делается один раз.
        #
        # Впереди, а не в конце: текст отказа с припиской про язык занимает несколько строк,
        # и позиция в хвосте теряется. Сначала где, потом что.
        if position is not None and not message.startswith("line "):
            self.message = "line %d: %s" % (position.line, message)
        else:
            self.message = message
        self.position = position
        self.mismatch = mismatch
        # Нет отдельного debug — его роль играет public: рассказывать больше нечего.
        self.debug = debug if debug is not None else message
        super().__init__(self._format())

    def приписать_позицию(self, position):
        """Дать позицию ошибке, поднятой без неё (слоем значений во время исполнения).

        Только если позиции ещё нет: самая внутренняя инструкция знает место точнее внешней,
        и внешняя её не перезаписывает. Номер строки встаёт впереди `message` — так же, как
        при создании с позицией. `debug` не трогается: он для нас, позиция там не нужна."""
        if self.position is not None or position is None:
            return
        self.position = position
        if not self.message.startswith("line "):
            self.message = "line %d: %s" % (position.line, self.message)
        self.args = (self._format(),)

    def _format(self):
        # ⚠ Только PUBLIC. Прежняя версия дописывала « (строка N, столбец M)» по-русски —
        # то есть `str(ошибки)` был вторым каналом с кириллицей к тому, кто его напечатает.
        # Позиция и так уже впереди `message` («line N: ...»).
        return self.message

    def __str__(self):
        return self.message

    @property
    def located_message(self):
        """Синоним `message`: позиция уже вписана в него при создании.

        Оставлен, чтобы код, успевший позвать это свойство, не сломался."""
        return self.message

    def to_dict(self):
        """Структурированное представление для отдачи на границе.
        Возвращает только простые данные."""
        pos = None
        if self.position is not None:
            pos = {"line": self.position.line, "column": self.position.column}
        # `message` уходит С ПОЗИЦИЕЙ: хост показывает его человеку, и позиция там нужна
        # больше всего. Разобранная позиция остаётся отдельным полем — для тех, кому нужна
        # не строка, а число.
        return {"kind": self.kind, "message": self.message, "position": pos,
                "mismatch": self.mismatch}

    def __repr__(self):
        return "TyphonError(kind=%r, message=%r, position=%r)" % (
            self.kind, self.message, self.position)


def burnout():
    """Готовая ошибка «серотонин исчерпан»."""
    # Текст намеренно не называет механизм ограничения (слово «серотонин» внутреннее),
    # но называет причину.
    return TyphonError(ErrorKind.BURNOUT, "Analysis of the run reports: the script did too much work. Reduce the amount of data or the number of steps")


def worker_crashed(detail=None):
    """Ошибка «процесс-исполнитель неожиданно погиб»."""
    # Public не называет устройство исполнения: ни процесса, ни исполнителя. Причина и
    # подробности — в debug.
    правда = "процесс-исполнитель неожиданно завершился"
    if detail:
        правда = правда + ": " + detail
    return TyphonError(ErrorKind.WORKER_CRASHED, "the script stopped unexpectedly", debug=правда)


def timed_out():
    """Ошибка «исполнитель снят по сторожу» (слой 8)."""
    return TyphonError(ErrorKind.TIMEOUT, "the script did not finish in time and was stopped", debug="исполнитель снят по сторожу: превышено отведённое время")


def protocol_violation(detail=None):
    """Ошибка «исполнитель прислал невозможное» — признак порчи или атаки (слой 8)."""
    # Порча протокола — дело хоста; агенту достаточно «internal error». Правда — в debug.
    правда = "исполнитель прислал невозможные данные (признак порчи или атаки)"
    if detail:
        правда = правда + ": " + detail
    return TyphonError(ErrorKind.PROTOCOL_VIOLATION, "internal error", debug=правда)
