# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тела-образцы для гейтов кода утверждений: сами тела содержат `eval`/`exec`, которые гейт обязан найти.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.** Тела здесь —
> данные теста (вход гейта), поэтому живут в `tests/_support/`: прямой `eval`/`exec` в тексте теста запрещён
> правилом линтера `tests_outside_world`. Тела нельзя заменить вызовом помощника: гейт читает код самого тела, и
> `eval` должен стоять в нём буквально. Помощник и тело, которое его зовёт (`uses_helper`), лежат в одном модуле:
> гейт находит помощника через глобальные имена тела.
"""

__all__ = ('body_with_eval', 'body_with_exec', 'uses_helper')


def body_with_eval(argument):
    return eval(argument) is True


def body_with_exec(argument):
    namespace = {}
    exec(argument, namespace)
    return namespace.get('ok') is True


def _helper_with_eval(text):
    return eval(text)


def uses_helper(argument):
    return _helper_with_eval(argument) is True
