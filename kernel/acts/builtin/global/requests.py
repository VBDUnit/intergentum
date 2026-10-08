# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Заявки корню на куски памяти: транспорт заявки — за интерфейсом (вердикт архитектора, вопрос 6 отчёта 1.8;
ТЗ 1.14 §2.8; записка `design_process_rooms.md` §6).

Сегменты выделяет только корень; ребёнку, которому не хватило места, нужно ПОПРОСИТЬ. Разбор почтового ящика 1.8
показал, что доставка нужна только заявке на толстый кусок:

- пополнение пула обычными кусками доставки не требует: фон корня держит свободных 2..4 каждым тактом сам, а свежесть
  отказа ребёнок сверяет по номеру прохода корня (`H_REFILL_SERVED` — счётчик проходов в шапке сегмента);
- толстый кусок — по размеру нагрузки конкретного писателя: заявка едет корню волной рассылки
  (`BroadcastRequestTransport`), корень сам занимает слот доски ответов на заявителя и отвечает в нём.

Ответы корня транспорту не принадлежат: флаг «исчерпан» с номером прохода и доска ответов по толстым кускам (статус
«создаётся/готово/отказано» + номер куска) лежат в управляющем сегменте — ребёнок видит их физикой общей памяти.
"""
from kernel.globals.hooks import FatRequest


class RootRequestTransport:
    """Интерфейс доставки заявок на толстые куски корню хранилища."""

    def request_fat(self, pid, token, need):
        """Проситель: заявка на толстый кусок под нагрузку `need` (повтор — тем же вызовом)."""
        raise NotImplementedError

    def pending_fat(self):
        """Корень: поступившие заявки этого хранилища — `(FatRequest, …)`; забранные повторно не выдаются."""
        raise NotImplementedError


class BroadcastRequestTransport(RootRequestTransport):
    """Заявка — волна `globals.fat_request` вверх по дереву (у ребёнка) или прямо во входящие (у корня).

    Ребёнок шлёт волну из тела акта через крючки менеджера: замка ядра и цикла событий отправка не ждёт (ждущий
    кусок поток сам может держать замок ядра). Корень принимает волну внутренним обработчиком в потоке читателя
    канала и кладёт заявку во входящие своего хранилища — по идентичности; чужому хранилищу (контейнер со своим
    сегментом) не обслуживается. Фон корня забирает входящие на каждом такте."""

    def __init__(self, store):
        self._store = store

    def _hooks(self):
        hooks = self._store.hooks
        if hooks is None:
            from kernel.globals.errors import GlobalStoreStateError
            raise GlobalStoreStateError(f'хранилище «{self._store.name}»: крючков менеджера нет — заявку корню '
                                        f'доставить некому')
        return hooks

    def request_fat(self, pid, token, need):
        hooks = self._hooks()
        if self._store.is_root:
            hooks.offer_fat_request(self._store.identity, FatRequest(pid, token, need))
        else:
            hooks.send_fat_request(self._store.identity, pid, token, need)

    def pending_fat(self):
        hooks = self._store.hooks
        return tuple(hooks.take_fat_requests(self._store.identity)) if hooks is not None else ()
