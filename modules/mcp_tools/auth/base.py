# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Авторизация запросов к сетевому серверу MCP — база (ТЗ модуля §4 `auth/`).

`headers_async()` — заголовки для каждого запроса: значения секретов читаются в момент запроса и сразу уходят
секретным аргументом акта (навык `modules` §7а: в переменных модуля их не держат). `unauthorized_async(ответ)` —
сервер ответил 401: может ли авторизация что-то сделать (обновить токен, пройти вход) — `True`, и запрос
повторяется один раз; иначе `False` — отказ вызова, текст отказа — `refusal` (если авторизации есть что сказать:
ссылка входа). Новый способ — наследник; транспорт знает только базу.
"""


class Authorizer:
    name = None
    refusal = None

    def __init__(self, ctx, server, settings):
        self.ctx = ctx
        self.server = server
        self.settings = settings

    async def headers_async(self):
        return {}

    async def unauthorized_async(self, status, headers):
        return False


class NoAuth(Authorizer):
    name = 'none'
