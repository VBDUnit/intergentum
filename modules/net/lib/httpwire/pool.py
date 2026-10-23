# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Правила пула соединений клиента (RFC 9112 §9.3): ключ соединения, можно ли вернуть его в пул, годно ли
простаивающее. Хранилище, часы и проверка сокета — у вызывающего: либа ввода-вывода и времени не знает."""
from .head import keep_alive


def pool_key(scheme, host, port, proxy):
    """Соединения взаимозаменяемы, если совпадают схема, хост, порт и прокси (туннель к одному поставщику через
    другой прокси — другое соединение)."""
    return scheme, host.lower(), int(port), proxy or ''


def reusable(response, framing, body_done):
    """Вернуть соединение в пул можно, если ответ дочитан, его конец задан не закрытием соединения и сервер не
    сказал «закрою» (`Connection: close`, HTTP/1.0 без keep-alive)."""
    return body_done and framing != 'close' and keep_alive(response)


def fresh(idle_since, now, idle_seconds):
    """Простаивающее соединение годно, пока простой меньше порога: сервер вот-вот закроет старое (типовой keep-alive
    серверов — 60–75 с), и запрос по нему встретит обрыв."""
    return now - idle_since < idle_seconds
