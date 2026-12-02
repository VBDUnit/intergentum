# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ресурс `net` — общий интерфейс всего, что кладётся в реестр модуля (арх net §10 «Владение ресурсами»): домен,
роль, владелец, закрытие, строка статуса. Реестр, сторож утечек, статус, проверка порта и выгрузка работают через этот
интерфейс и не знают классов доменов: новый домен наследует свои ресурсы отсюда и ничего в общем коде не правит
(`modules/net/DEVELOPING.md`)."""
from sync.atomic import Atomic

#: Квант долгих ожиданий тел и ресурсов `net` (входящие, ответ сокета, передача сокета веб-сокету), с: побудка по
#: событию мгновенна, квант — только частота перепроверки «жив ли ждущий»; умолчание слоя (0,1 с) на простаивающем
#: сервере будило бы цикл десятки раз в секунду ради ничего (замер soak 23.10: ждущий `accept.next` — +7 % процессора).
IDLE_QUANTUM = 0.5

#: Роли ресурса (поле `role`): слушатель; соединение, открытое нами; принятое; открытый ответ клиента. Статус и
#: проверка порта работают по ролям, не по классам — новый домен ничего в них не правит.
ROLE_LISTENER = 'listener'
ROLE_OUTGOING = 'outgoing'
ROLE_INCOMING = 'incoming'
ROLE_RESPONSE = 'response'


class Resource:
    """Живой ресурс `net` — то, что кладётся в реестр: у него домен (`http_server`, `tcp`, `ws`, …), роль, владелец и
    закрытие из любого потока. Новый домен наследует свои ресурсы отсюда; сторож утечек, статус и выгрузка модуля
    работают с ним без правок.

    `close()` — закрыть (вежливо, если домен умеет); `force_close()` — без вежливости (сторож, выгрузка); оба —
    идемпотентны. `status_row()` — строка снимка `net.status.read`: только адреса, порты, владельцы, счётчики (тел,
    заголовков, адресов с query-строкой — никогда)."""

    domain = None
    role = None

    def __init__(self, hub, prefix, owner_module, owner_execution):
        self.hub = hub
        self.id = hub.next_id(prefix)
        self.owner_module = owner_module
        self.owner_execution = owner_execution

    def close(self):
        raise NotImplementedError(f'{type(self).__name__}: ресурс обязан уметь закрываться')

    def force_close(self):
        self.close()

    def status_row(self):
        return {'domain': self.domain, 'role': self.role, 'owner_module': self.owner_module,
                'owner_activity': self.owner_execution[0] if self.owner_execution else None}


class ListenerResource(Resource):
    """Слушатель любого домена: адрес, порт, TLS, потолок и счётчик отказов, живые соединения (`connection_count`)."""

    role = ROLE_LISTENER

    def __init__(self, hub, prefix, address, port, owner_module, owner_execution, tls=None):
        super().__init__(hub, prefix, owner_module, owner_execution)
        self.address = address
        self.port = port
        self.tls = tls
        self.closed = False
        self.limit_total = Atomic(0)     # отказов сверх потолка за жизнь слушателя (статус для диагностики)

    def connection_count(self):
        raise NotImplementedError(f'{type(self).__name__}: слушатель обязан считать свои соединения')

    def status_row(self):
        row = super().status_row()
        row.update(address=self.address, port=self.port, connections=self.connection_count(),
                   limit_rejected=self.limit_total.get(), tls=self.tls is not None)
        return row
