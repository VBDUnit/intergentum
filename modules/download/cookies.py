# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Куки модуля скачивания (решения владельца 09.11; ТЗ `TZ_download_browser_like_2026-11-09` В2): одно хранилище в
памяти модуля на всю систему — как один браузер; до перезапуска, в снимок не идёт (кеш: сервер поставит заново).
Многие защиты ставят куку первым ответом и ждут её во втором запросе — в цепочке переадресаций и при следующем заходе
на тот же сайт.

Правила — RFC 6265 в объёме, нужном навигации верхнего уровня (так ходит модуль): домен (`Domain` — кука и для
поддоменов; без него — только для самого хоста), путь (`Path`, иначе каталог адреса), `Secure` (только по `https`, и
ставить её может только ответ по `https`), срок (`Max-Age` сильнее `Expires`; истёкшая не уходит и стирает прежнюю).
`HttpOnly` и `SameSite` навигации не мешают. `Domain`, который не накрывает хост ответа, или домен верхнего уровня
(без точки) — кука отвергается (сайт не ставит куки чужим сайтам). Списка публичных суффиксов нет: кука на `co.uk`
от `a.co.uk` примется — утечка только между сайтами в этой зоне, и только наших же анонимных кук.

Не `http.cookiejar` из stdlib: он сам читает часы мимо актов; время здесь — грубые часы ядра, их передаёт вызывающий.
Потолки (`[cookies]`): кук на домен, всего, длина одной; сверх — вытесняется самая старая (как у браузеров).

Хранилище — `ConcurrentDict` слоя 006 «домен → кортеж кук» (кортеж неизменяемый, замена целиком под замком
словаря): тела тулов качают параллельно."""
import dataclasses
import email.utils

from modules.download import urls
from sync.collections_concurrent import ConcurrentDict

SECURE_SCHEME = 'https'
ROOT = '/'


@dataclasses.dataclass(frozen=True)
class Cookie:
    name: str
    value: str
    domain: str
    host_only: bool
    path: str
    secure: bool
    #: Момент истечения, секунды эпохи; `None` — до конца «сеанса» (до перезапуска системы).
    expires: float | None
    #: Порядок постановки (секунды грубых часов) — вытеснение старых и порядок в заголовке при равной длине пути.
    stamp: float

    def key(self):
        return self.name, self.domain, self.host_only, self.path

    def expired(self, now):
        return self.expires is not None and self.expires <= now


def _default_path(path):
    """Путь по умолчанию (RFC 6265 §5.1.4): каталог пути адреса."""
    if not path.startswith(ROOT) or path.count(ROOT) == 1:
        return ROOT
    return path[:path.rfind(ROOT)]


def _path_matches(request_path, cookie_path):
    if request_path == cookie_path:
        return True
    if request_path.startswith(cookie_path):
        return cookie_path.endswith(ROOT) or request_path[len(cookie_path)] == ROOT
    return False


def _domain_matches(host, domain):
    return host == domain or (host.endswith('.' + domain) and not urls.is_ip(host))


def _date(text):
    """Дата `Expires` → секунды эпохи; непонятная — `None` (кука сеансовая, как у браузера при битой дате)."""
    try:
        moment = email.utils.parsedate_to_datetime(text.replace('-', ' '))
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    return moment.timestamp() if moment.tzinfo is not None else None


def parse(url, line, now, max_bytes):
    """Одна строка `Set-Cookie` ответа на `url` → `Cookie` или `None` (отвергнута)."""
    scheme, _, path, _ = urls.split(url)
    host, _ = urls.host_port(url)
    pair, *attributes = line.split(';')
    name, eq, value = pair.partition('=')
    name, value = name.strip(), value.strip()
    if not eq or not name or len(name.encode('latin-1', 'replace')) + len(value.encode('latin-1', 'replace')) \
            > max_bytes:
        return None
    domain, cookie_path, secure, expires, max_age = '', '', False, None, None
    for attribute in attributes:
        key, _, argument = attribute.partition('=')
        key, argument = key.strip().lower(), argument.strip()
        if key == 'domain' and argument:
            domain = argument.lstrip('.').lower().rstrip('.')
        elif key == 'path':
            cookie_path = argument
        elif key == 'secure':
            secure = True
        elif key == 'expires':
            expires = _date(argument)
        elif key == 'max-age' and argument.lstrip('-').isdigit():
            max_age = int(argument)
    if max_age is not None:
        expires = now + max_age if max_age > 0 else now
    if secure and scheme != SECURE_SCHEME:
        return None
    if domain:
        if not _domain_matches(host, domain) or ('.' not in domain and domain != host):
            return None
        host_only = False
    else:
        domain, host_only = host, True
    if not cookie_path.startswith(ROOT):
        cookie_path = _default_path(path)
    return Cookie(name, value, domain, host_only, cookie_path, secure, expires, now)


class Jar:
    """Хранилище кук модуля: `store` — по ответу, `header` — к запросу. `now` — секунды эпохи грубых часов ядра."""

    def __init__(self):
        self._domains = ConcurrentDict('download.cookies')

    def clear(self):
        self._domains.clear()

    def store(self, url, set_cookie, now, limits):
        """Строки `Set-Cookie` ответа (`net` склеивает их через перевод строки) — в хранилище."""
        for line in (set_cookie or '').split('\n'):
            cookie = parse(url, line, now, limits.max_cookie_bytes) if line.strip() else None
            if cookie is not None:
                self._domains.update_or_remove(cookie.domain, self._putter(cookie, now, limits.max_per_domain))
        self._trim(limits.max_total)

    @staticmethod
    def _putter(cookie, now, cap):
        def put(found, previous):
            kept = [item for item in (previous if found else ()) if item.key() != cookie.key()
                    and not item.expired(now)]
            if not cookie.expired(now):
                kept.append(cookie)
            kept.sort(key=lambda item: item.stamp)
            kept = kept[-cap:]
            return bool(kept), tuple(kept)
        return put

    def _trim(self, cap):
        """Всего кук не больше `cap`: сверх — самые старые по всему хранилищу."""
        everything = [cookie for group in self._domains.values_snapshot() for cookie in group]
        if len(everything) <= cap:
            return
        everything.sort(key=lambda item: item.stamp)
        doomed = {(cookie.domain, cookie.key()) for cookie in everything[:len(everything) - cap]}
        for domain in {domain for domain, _ in doomed}:
            self._domains.update_or_remove(domain, lambda found, previous, domain=domain: (
                bool(rest := tuple(item for item in (previous or ()) if (domain, item.key()) not in doomed)), rest))

    def header(self, url, now):
        """Значение `Cookie` для запроса на `url` (`''` — кук нет): длинный путь раньше, затем старшие (RFC 6265 §5.4)."""
        scheme, _, path, _ = urls.split(url)
        host, _ = urls.host_port(url)
        labels = host.split('.')
        candidates = {host} if urls.is_ip(host) else {'.'.join(labels[index:]) for index in range(len(labels))}
        chosen = []
        for domain in candidates:
            found, group = self._domains.try_get(domain)
            for cookie in (group if found else ()):
                if cookie.expired(now) or (cookie.secure and scheme != SECURE_SCHEME):
                    continue
                if (host != cookie.domain) if cookie.host_only else not _domain_matches(host, cookie.domain):
                    continue
                if _path_matches(path, cookie.path):
                    chosen.append(cookie)
        chosen.sort(key=lambda item: (-len(item.path), item.stamp))
        return '; '.join(f'{cookie.name}={cookie.value}' for cookie in chosen)
