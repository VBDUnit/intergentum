# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Билеты возобновления TLS 1.3 (RFC 8446 §4.6.1, §4.2.11) и хранилище билетов.

Правила — как у Chrome (net::SSLClientSessionCache поверх BoringSSL):
- ключ — (хост, порт, профиль); на ключ — два последних билета; билет TLS 1.3 одноразовый: взят для
  попытки — из хранилища ушёл, новое соединение получит от сервера свежие;
- ключей не больше 1024; при переполнении уходит тот, к которому дольше всех не обращались (LRU);
- раз в 256 выдач — уборка просроченных по всему хранилищу;
- срок билета — меньшее из «срока от сервера» и 7 суток (RFC 8446 §4.6.1), и вдобавок не дольше 7 суток
  от последнего *полного* рукопожатия: возобновление не продлевает доверие к сертификату (как в BoringSSL —
  auth_timeout); билет с истёкшим листом не предлагается.

Хранилище не зависит ни от существа, ни от сессии: его можно держать сутками и отдавать разным сессиям.
Замок — от вызывающего (библиотека не трогает threading): TicketStore(lock=threading.Lock()). Без замка
хранилище годится только для одного потока.
"""

from dataclasses import dataclass

__all__ = ['Ticket', 'TicketStore', 'MAX_TICKET_LIFETIME', 'TICKETS_PER_KEY', 'MAX_KEYS', 'SWEEP_EVERY']

MAX_TICKET_LIFETIME = 604800  # RFC 8446 §4.6.1: не больше 7 суток; так же — потолок от полного рукопожатия
TICKETS_PER_KEY = 2           # Chrome: два последних сеанса на ключ
MAX_KEYS = 1024               # Chrome: SSLClientSessionCache, max_entries
SWEEP_EVERY = 256             # Chrome: проверка сроков раз в 256 обращений


@dataclass(frozen=True)
class Ticket:
    ticket: bytes          # непрозрачный идентификатор от сервера
    psk: bytes             # HKDF-Expand-Label(resumption_master_secret, "resumption", nonce)
    hash_name: str         # хеш шифра, при котором билет выдан (сервер обязан выбрать шифр с тем же хешем)
    cipher_suite: int
    age_add: int
    lifetime: int          # секунды (уже урезано до 7 суток)
    issued_at: float       # doors.now() в момент получения
    host: str
    peer_certificate: bytes
    peer_chain: tuple      # проверенная при полном рукопожатии цепочка (объекты Certificate)
    auth_time: float = 0.0  # когда было полное рукопожатие, на котором проверен сертификат

    def usable(self, now: float) -> bool:
        age = now - self.issued_at
        if age < 0 or age >= self.lifetime:
            return False
        if not 0 <= now - self.auth_time < MAX_TICKET_LIFETIME:
            return False
        leaf = self.peer_chain[0] if self.peer_chain else None
        if leaf is None:
            return False
        return leaf.not_before <= now <= leaf.not_after

    def obfuscated_age(self, now: float) -> int:
        ms = int((now - self.issued_at) * 1000)
        return (ms + self.age_add) & 0xFFFFFFFF


class _NoLock:
    """Пустой замок — для хранилища одного потока (по умолчанию и внутри сессии без внешнего хранилища)."""

    __slots__ = ()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class TicketStore:
    """Хранилище билетов TLS 1.3. Всё изменяемое — внутри объекта и только под его замком.

    lock — любой объект с протоколом контекстного менеджера, взаимно исключающий (threading.Lock() и т. п.);
    нужен, если хранилище делят несколько потоков. Время приходит снаружи (doors.now() в вызовах).
    """

    __slots__ = ('_d', '_lock', '_ops')

    def __init__(self, lock=None):
        if lock is None:
            lock = _NoLock()
        elif not (callable(getattr(lock, '__enter__', None)) and callable(getattr(lock, '__exit__', None))):
            raise TypeError('lock — объект-замок с __enter__/__exit__ (например, threading.Lock())')
        self._d = {}       # ключ → список билетов; порядок ключей в dict = давность обращения (LRU)
        self._lock = lock
        self._ops = 0

    def put(self, key, ticket: Ticket) -> None:
        if not isinstance(ticket, Ticket):
            raise TypeError('ticket — Ticket')
        with self._lock:
            lst = self._d.pop(key, None) or []
            lst.append(ticket)
            del lst[:-TICKETS_PER_KEY]
            self._d[key] = lst                     # в конец — самый свежий
            while len(self._d) > MAX_KEYS:
                del self._d[next(iter(self._d))]   # самый давний

    def take(self, key, now: float):
        """Самый свежий годный билет (он из хранилища уходит) или None. Негодные по ключу выбрасываются."""
        with self._lock:
            self._ops += 1
            if self._ops >= SWEEP_EVERY:
                self._ops = 0
                self._sweep(now)
            lst = self._d.pop(key, None)
            found = None
            while lst:
                t = lst.pop()
                if t.usable(now):
                    found = t
                    break
            if lst:
                self._d[key] = lst                 # в конец: к ключу только что обращались
            return found

    def _sweep(self, now):
        for k in list(self._d):
            lst = [t for t in self._d[k] if t.usable(now)]
            if lst:
                self._d[k] = lst
            else:
                del self._d[k]

    def clear(self) -> None:
        with self._lock:
            self._d.clear()
            self._ops = 0

    def __len__(self) -> int:
        with self._lock:
            return sum(len(v) for v in self._d.values())
