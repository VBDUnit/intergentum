# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Транспорт до сервера MCP — база (ТЗ модуля §4; арх §10): как довезти байты сообщений туда и обратно.

Транспорт знает канал (процесс, HTTP) и кадрирование, но не протокол: разобранные кадры он отдаёт соединению
(`await on_items(элементы)` — сообщения и `BadFrame`; насос ждёт этот вызов, и пауза ингибитора внутри него —
обратное давление на сервер), конец канала — `on_closed(причина)`. Обе отдачи — в цикле событий
ядра, из задач модуля. Ввод-вывод — только актами (ядра и поставщиков), каждый вызов — с подсказкой `mcp`.

Наследник объявляет `name` (транспорт модели конфига) и `liftable` — может ли модуль сам поднять сервер заново
(локальный процесс — да; удалённый сервис — нет: его падение — просто ошибка вызова). Реестр — `TRANSPORTS` пакета.
"""

from modules.mcp_tools.lib.mcpwire import framing

#: Подсказка вызова актов: этот процессный или сетевой акт работает на вызов MCP (концепт «Регистрация MCP-тулов»;
#: канон подсказок 041).
HINTS = ('mcp',)


class TransportClosedError(ConnectionError):
    """Канал до сервера закрыт или не открылся: ответ внешнего мира (наследник `OSError`), не поломка модуля."""


class Transport:
    name = None
    liftable = False
    #: Кадрирование исходящих (и входящих, если транспорт не режет их сам по ответам): у stdio — строки.
    FRAMER = framing.LineFramer

    def __init__(self, ctx, server, settings, framer, on_items, on_closed):
        self.ctx = ctx
        self.server = server
        self.settings = settings
        self.framer = framer
        self.on_items = on_items
        self.on_closed = on_closed

    async def open_async(self):
        raise NotImplementedError

    async def send_async(self, data):
        raise NotImplementedError

    def alive(self):
        raise NotImplementedError

    async def close_async(self):
        raise NotImplementedError

    def negotiated(self, info):
        """Рукопожатие состоялось (`ServerInfo`: версия, возможности): транспорт узнаёт, что ему нужно знать о
        сессии (заголовок версии HTTP, поток сообщений сервера). У stdio — нечего."""
        return None

    def failure_details(self):
        """Что транспорт знает о причине смерти сервера (хвост stderr процесса) — текст для агента или `''`."""
        return ''

    def act(self, name):
        return self.ctx.kernel_get_act_atomic(name)
