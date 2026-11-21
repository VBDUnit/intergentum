# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ошибки движка деревьев утверждений (концепт 042 «Судьба ошибок по стадиям»; арх 042 §4–§5; записка §6).

Три семейства по стадиям: регистрация (гейты), загрузка дерева (лимиты; в строгом режиме — все находки), проверка
(третий исход: исключение, которое движок бросает сам — заглушка, отсутствующее время, синхронный контекст, лимит
аргумента). Исключения из ТЕЛ утверждений движок не оборачивает: они пролетают к вызывающему как есть.
"""


class RulesEngineError(Exception):
    """Общая база ошибок движка правил."""


class AssertionRegistrationError(RulesEngineError):
    """Гейт регистрации отверг утверждение: проза, имя, схема, тело, коллизия, код и регулярки."""


class AssertionTreeError(RulesEngineError):
    """Ошибка загрузки дерева, которую нельзя превратить в заглушку."""


class AssertionTreeLimitError(AssertionTreeError):
    """Превышен лимит дерева (глубина 256, узлов 1 050 992): канон — ошибка, не заглушка."""


class AssertionTreeLoadError(AssertionTreeError):
    """Строгая загрузка (`strict=True`): вместо заглушек — все находки разом."""

    def __init__(self, message, issues):
        super().__init__(message)
        self.issues = tuple(issues)


class AssertionCheckError(RulesEngineError):
    """Ошибка времени проверки, которую бросает сам движок (третий исход, никогда не «ложь»)."""


class AssertionStubError(AssertionCheckError):
    """Проверка дошла до заглушки: тип не нашёлся или узел не загрузился (`error.missing_assertion`)."""


class AssertionRaisedError(AssertionCheckError):
    """`error.always_raise`: утверждение, которое всегда бросает исключение с заданным текстом."""


class AssertionSyncViolationError(AssertionCheckError):
    """Дерево без `is_sync_allowed` проверяется из синхронного обработчика или атомарной операции (З-10)."""


class AsyncAssertionInSyncCheckError(AssertionCheckError):
    """Синхронный прогон встретил асинхронный узел без готового синхронного ответа (`can_run_sync` — «нет»)."""


class AssertionLimitError(AssertionCheckError):
    """Проверяемый аргумент превышает лимиты концепта 042 (строка, байты, элементы, число)."""


class AssertionContextError(AssertionCheckError):
    """В контексте проверки нет того, что обязан положить проверяющий (время для `dt.now_asserts`)."""


class AssertionGlobalError(AssertionCheckError):
    """Живой параметр `{{global.*}}`: переменной нет или её значение не годится параметру после подстановки."""


class AssertionReferenceError(AssertionCheckError):
    """Ссылка `{ ref = "имя" }` на другой аргумент: корень проверки не словарь, аргумента нет или его значение не
    годится параметру."""


class HistoricalFactsUnavailable(AssertionCheckError):
    """Исторический источник не устанавливает факт или не поддерживает операцию."""


class AssertionUnavailableError(AssertionCheckError):
    """Нужная утверждению функция ядра ещё не существует (функция токенов — менеджер мультимодальности)."""
