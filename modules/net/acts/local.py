# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тело акта `net.local.addresses` (арх net §10; ТЗ модуля net §6.5 «Адреса машины»): сетевые адреса этой машины.

Источники — stdlib, без пакетов: основной исходящий адрес (UDP-сокет с `connect` без отправки — ОС выбирает маршрут,
пакет не уходит), адреса имени хоста (`getaddrinfo`), адреса интерфейсов там, где stdlib их сопоставляет (Linux:
`if_nameindex` + `ioctl` для IPv4, `/proc/net/if_inet6` для IPv6), петлевые. Порядок: основной исходящий — первым
(его ищет потребитель: ссылка входа с телефона по адресу в локальной сети), петлевые — последними."""
import ipaddress
import socket
import sys
import time

from modules.net.acts.passport import LOCAL, act
from sync.base import deadline_sanity
from sync.threads import run_blocking

#: Срок сбора в пуле: разрешение имени хоста на некоторых ОС ждёт DNS — секунды, с запасом.
STEP_DEADLINE = 30.0
#: Адреса документации (RFC 5737, RFC 3849): `connect` UDP на них только выбирает маршрут, пакет не уходит.
_PROBE = ((socket.AF_INET, '192.0.2.1'), (socket.AF_INET6, '2001:db8::1'))
#: `SIOCGIFADDR` Linux (`linux/sockios.h`) и смещение адреса в ответе (`struct ifreq`: имя 16 байт, `sockaddr_in`:
#: семейство 2, порт 2, адрес 4).
_SIOCGIFADDR = 0x8915
_IFREQ_SIZE = 40
_IPV4_AT = 20
_FAMILIES = {socket.AF_INET: 'ipv4', socket.AF_INET6: 'ipv6'}


def _plain(address):
    """IPv6 из `getaddrinfo` несёт зону (`fe80::1%eth0`) — адрес без неё."""
    return address.split('%', 1)[0]


def _outbound(found):
    for family, probe in _PROBE:
        try:
            with socket.socket(family, socket.SOCK_DGRAM) as sock:
                sock.connect((probe, 9))
                found.append((family, sock.getsockname()[0], None))
        except OSError:
            continue  # нет маршрута этого семейства — нет и основного адреса этого семейства


def _hostname(found):
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, type=socket.SOCK_STREAM)
    except OSError:
        return  # имя хоста не разрешается — на машине без DNS это норма
    for family, _type, _proto, _name, sockaddr in infos:
        if family in _FAMILIES:
            found.append((family, sockaddr[0], None))


def _linux_interfaces(found):
    import fcntl
    try:
        names = socket.if_nameindex()
    except OSError:
        return
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        for _index, name in names:
            request = name.encode('utf-8')[:15].ljust(_IFREQ_SIZE, b'\0')
            try:
                answer = fcntl.ioctl(sock.fileno(), _SIOCGIFADDR, request)
            except OSError:
                continue  # у интерфейса нет IPv4
            found.append((socket.AF_INET, socket.inet_ntoa(answer[_IPV4_AT:_IPV4_AT + 4]), name))
    try:
        with open('/proc/net/if_inet6', encoding='ascii') as table:
            lines = table.read().splitlines()
    except OSError:
        return  # IPv6 выключен в ядре
    for line in lines:
        fields = line.split()
        if len(fields) >= 6 and len(fields[0]) == 32:
            packed = bytes.fromhex(fields[0])
            found.append((socket.AF_INET6, socket.inet_ntop(socket.AF_INET6, packed), fields[5]))


def _loopback_ipv6():
    if not socket.has_ipv6:
        return False
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as sock:
            sock.bind(('::1', 0))
    except OSError:
        return False
    return True


def _collect():
    found = []
    _outbound(found)
    _hostname(found)
    if sys.platform.startswith('linux'):
        _linux_interfaces(found)
    found.append((socket.AF_INET, '127.0.0.1', None))
    if _loopback_ipv6():
        found.append((socket.AF_INET6, '::1', None))
    names = {}
    order = []
    for family, address, interface in found:
        key = ipaddress.ip_address(_plain(address))
        if key not in names:
            order.append((family, key))
            names[key] = interface
        elif names[key] is None:
            names[key] = interface  # имя интерфейса узнали из другого источника
    rows = [{'address': str(key), 'family': _FAMILIES[family], 'loopback': key.is_loopback,
             'private': key.is_private, 'interface': names[key]} for family, key in order]
    rows.sort(key=lambda row: row['loopback'])  # сортировка устойчива: основной исходящий остаётся первым
    return rows


async def addresses():
    return await run_blocking(_collect, sanity=deadline_sanity(STEP_DEADLINE, time.monotonic))


PASSPORTS = (
    act('net.local.addresses', addresses, (),
        'сетевые адреса этой машины → [{address, family, loopback, private, interface}]; основной исходящий — '
        'первым', categories=LOCAL),
)
