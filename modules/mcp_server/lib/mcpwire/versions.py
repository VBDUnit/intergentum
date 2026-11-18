# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Версии протокола MCP: дата и набор возможностей как данные (спека MCP «Lifecycle → Version negotiation» и журналы
изменений версий).

Договор: клиент предлагает свою новейшую версию в `initialize`; сервер отвечает той же, если знает её, иначе своей
новейшей; клиент принимает ответ, только если знает и разрешает его. Различия версий, которые видит либа и модуль, —
признаки класса, а не сравнения дат по коду: новая версия — новый наследник с поправленными признаками и строка в
`VERSIONS`.
"""
from .errors import VersionError


class ProtocolVersion:
    """База: признаки — атрибуты класса. Версия 2024-11-05 — первая опубликованная, от неё и умолчания."""

    date = None
    #: Пачки JSON-RPC (массив сообщений одним кадром).
    batches = False
    #: Блок содержимого `audio`.
    audio = False
    #: Аннотации тулов (`readOnlyHint`, `idempotentHint`, …).
    tool_annotations = False
    #: Блок `resource_link` в ответах тулов.
    resource_link = False
    #: `outputSchema` тула и `structuredContent` ответа.
    structured_output = False
    #: Запросы `elicitation/create` от сервера.
    elicitation = False
    #: Поле `title` у тулов, ресурсов, промптов и сведений о сервере.
    titles = False
    #: Заголовок HTTP `MCP-Protocol-Version` на каждом запросе после рукопожатия.
    version_header = False
    #: Транспорт Streamable HTTP (до него — старый HTTP+SSE).
    streamable_http = False

    def __repr__(self):
        return f'ProtocolVersion({self.date})'


class V2024_11_05(ProtocolVersion):
    date = '2024-11-05'


class V2025_03_26(V2024_11_05):
    date = '2025-03-26'
    batches = True
    audio = True
    tool_annotations = True
    streamable_http = True


class V2025_06_18(V2025_03_26):
    date = '2025-06-18'
    batches = False                    # пачки сняты из спеки
    resource_link = True
    structured_output = True
    elicitation = True
    titles = True
    version_header = True


class V2025_11_25(V2025_06_18):
    date = '2025-11-25'


#: Все известные версии по дате; новейшие — в конце.
VERSIONS = {cls.date: cls() for cls in (V2024_11_05, V2025_03_26, V2025_06_18, V2025_11_25)}
#: Версия, которую подразумевает сервер, не приславший заголовка версии в HTTP (спека 2025-06-18 «Transports»).
ASSUMED_WITHOUT_HEADER = VERSIONS['2025-03-26']


def known(date):
    """Версия по дате или `None`."""
    return VERSIONS.get(date)


def preferred(dates):
    """Порядок предпочтения клиента (список дат, первая — желанная) → кортеж версий. Неизвестная дата — отказ."""
    out = []
    for date in dates:
        version = VERSIONS.get(date)
        if version is None:
            raise VersionError(f'версия протокола {date!r} либе неизвестна (знает: {", ".join(VERSIONS)})')
        if version not in out:
            out.append(version)
    if not out:
        raise VersionError('список версий пуст')
    return tuple(out)


def accept(answered, allowed):
    """Ответ сервера на договор → версия. Ответ не из разрешённых — `VersionError` (клиент обязан разорвать связь)."""
    for version in allowed:
        if version.date == answered:
            return version
    raise VersionError(f'сервер ответил версией {answered!r}, клиент разрешает {", ".join(v.date for v in allowed)}')
