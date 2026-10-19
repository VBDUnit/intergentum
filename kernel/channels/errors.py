# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ошибки канала процесса и рассылки (ТЗ 1.14 §1 п.3–8; записка `design_process_rooms.md`); ошибки слоя запросов
(ТЗ 1.15е) и текст ошибки для ответа."""


def error_text(error):
    """Текст ошибки в ответе мира: класс и причина — по нему инициатор поднимает свой класс (лок) или читает."""
    return f'{type(error).__name__}: {error}'



class ChannelError(Exception):
    """Ошибка канала мира или рассылки."""


class StdioCaptureError(ChannelError, RuntimeError):
    """Захват канала процесса вне `init` модуля (ТЗ 1.14 §1 п.3): захват — только из `init`."""


class StdioHandleClosedError(ChannelError, RuntimeError):
    """Дверь владельца канала погашена: модуль выгружен или канал закрыт ядром."""


class ChannelOverflowError(ChannelError, RuntimeError):
    """Очередь записи канала полна: собеседник не успевает читать; сообщение не принято (не потеряно молча)."""


class BroadcastPayloadError(ChannelError, ValueError):
    """Нагрузка волны не годится: не укладывается в 078 без асинхронного чтения тел или больше потолка."""


class BroadcastNoChannelsError(ChannelError, RuntimeError):
    """Рассылку с ожиданием не начать: каналов миров нет или все закрыты (ТЗ 2.6, приложение 06b §2.3) — ждать
    нечего, и локальное событие «прибыла» не рождается."""


class RequestError(ChannelError, RuntimeError):
    """Ошибка слоя запросов (ТЗ 1.15е): наследники — диагностируемые частные случаи."""


class NoRouteError(RequestError):
    """Маршрута к миру нет: корень его не знает (мир ещё не доложился или уже отвалился) — клиент вправе повторить."""


class RequestBoxLimitError(RequestError):
    """Потолок живых ящиков запросов у этого мира (настройка `request_box_limit`): клиент плодит запросы без ответа."""


class RequestDeadlineError(RequestError):
    """Обработчик запроса не уложился в дедлайн запроса (у получателя — потолок работы обработчика)."""


class UnknownRequestError(RequestError):
    """Вид запроса неизвестен этому миру: версии миров разошлись."""


class RequestHandlerError(RequestError):
    """Обработчик вида запроса от модуля не принят или не снят (приложение 06b §2.4): чужой префикс вида, повтор
    вида, не `async def`, снятие чужого или ядерного обработчика."""


class ReplyError(RequestError):
    """Ошибка мира в ответе: текст класса и причины, как его прислал отвечающий (в `RequestOutcome.replies`)."""
