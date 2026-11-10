# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""«Сеть» в памяти подставного `net`: адрес (без строки запроса) → ответ `{status, headers, body}`; тест кладёт
страницы, акт отвечает ими и записывает запросы (метод, полный адрес, заголовки) для проверок.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
#: Адрес без строки запроса → ответ.
PAGES = {}
#: Запросы по порядку: `(метод, адрес, заголовки)`.
REQUESTS = []
#: Аргумент `wire` каждого запроса по порядку.
WIRES = []


def reset():
    PAGES.clear()
    REQUESTS.clear()
    WIRES.clear()


def page(url, body, status=200, headers=None):
    PAGES[url] = {'status': status, 'headers': dict(headers or {'content-type': 'text/html; charset=utf-8'}),
                  'body': body}
