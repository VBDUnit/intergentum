# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Профиль браузера (решения владельца 07.11, 09.11 и 10.11; ТЗ `TZ_download_browser_like_2026-11-09`, письмо сессии
канона 10.11): модуль скачивания говорит с сайтами, как обычный Chrome на компьютере, — сайты с защитой от роботов
реже режут запрос из двух заголовков с самоназванием клиента.

Что говорить сайту — здесь; как соединяться и «кто я» — `net`. Скачивание всегда идёт соединением «как Chrome»
(`wire = chrome` актов `net.http_client.*`; обычное соединение — только запасной путь самого `net`). Заголовки «кто я»
(`User-Agent`, `sec-ch-ua*`) обязаны совпадать с отпечатком соединения, поэтому их значения ставит `net` из своего
профиля Chrome (версия и платформа); профиль модуля отмечает только их МЕСТО — пустым значением. Версии Chrome модуль
не знает вовсе.

Профиль — ДАННЫЕ в настройках (`[browser.profiles.<имя>].headers`): список пар «имя, значение» в порядке браузера
(порядок — часть отпечатка, поэтому список, а не таблица). Пустое значение в профиле — заголовок уходит пустым на своём
месте, значение ставит соединение. Подстановки — то, что модуль знает только в момент запроса:
- `{accept_language}` — язык (аргумент `language` тула, иначе `[browser].language`; `system` — язык системы);
- `{sec_fetch_site}` — `none` у первого запроса (адрес «набран руками»), дальше по цепочке переадресаций —
  `same-origin` / `same-site` / `cross-site` относительно первого адреса (так считает браузер);
- `{accept_encoding}` — `gzip, deflate, br` (распаковку модуль делает сам, `br` — копией распаковщика brotli
  `lib/microbrowsing`; решение владельца 10.11 В6), у запроса диапазона — `identity` (как Chrome);
- `{referer}`, `{cookie}` — пусто после подстановки — заголовок не ставится вовсе.
Заголовок, которого профиль не назвал, модуль сам не добавляет; сверх профиля — только служебные (`Range`), в конце."""
import dataclasses

from modules.download import state, urls

#: Соединение скачивания — «как Chrome» (аргумент `wire` актов `net`).
WIRE = 'chrome'
SYSTEM = 'system'
LANGUAGE_VARIABLE = 'kernel_language'
FIRST = 'none'
SAME_ORIGIN = 'same-origin'
SAME_SITE = 'same-site'
CROSS_SITE = 'cross-site'
COMPRESSED = 'gzip, deflate, br'
IDENTITY = 'identity'
#: Регион по умолчанию к языку системы — как у браузера, поставленного с этим языком (`ru` → `ru-RU`). Нет в списке —
#: язык без региона.
REGIONS = {'ru': 'RU', 'en': 'US', 'de': 'DE', 'fr': 'FR', 'es': 'ES', 'it': 'IT', 'pt': 'BR', 'uk': 'UA', 'be': 'BY',
           'kk': 'KZ', 'pl': 'PL', 'cs': 'CZ', 'nl': 'NL', 'tr': 'TR', 'ja': 'JP', 'ko': 'KR', 'zh': 'CN'}


@dataclasses.dataclass(frozen=True)
class Browsing:
    """Что агент сказал о запросе сверх адреса: откуда пришёл (`referer`) и на каком языке просит (`language`)."""
    referer: str = ''
    language: str = ''


def _system_language():
    found, value = state.CTX.kernel_global_try_get_atomic(LANGUAGE_VARIABLE)
    return value if found and isinstance(value, str) and value.strip() else 'en'


def accept_language(language=''):
    """Значение `Accept-Language`: аргумент тула → настройка → язык системы. Строка с `,` или `;` — уже готовое
    значение заголовка, как есть; тег языка (`ru`, `en-GB`) — список, как у браузера с этим языком: сам тег, язык без
    региона, затем английский (`ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7`)."""
    chosen = (language or '').strip() or state.SETTINGS.browser.language.strip() or SYSTEM
    if chosen.lower() == SYSTEM:
        chosen = _system_language()
    if ',' in chosen or ';' in chosen:
        return chosen
    primary, _, region = chosen.replace('_', '-').partition('-')
    primary = primary.lower()
    region = region.upper() or REGIONS.get(primary, '')
    tags = [f'{primary}-{region}' if region else primary]
    if region:
        tags.append(primary)
    for extra in ('en-US', 'en'):
        if extra not in tags and not (primary == 'en' and extra == 'en-US' and region):
            tags.append(extra)
    weighted = [tags[0]] + [f'{tag};q={max(1, 9 - index) / 10:.1f}' for index, tag in enumerate(tags[1:])]
    return ','.join(weighted)


def fetch_site(first_url, url, hop):
    """`Sec-Fetch-Site` очередного запроса цепочки (Fetch Metadata: инициатор — первый адрес)."""
    if hop == 0:
        return FIRST
    if urls.origin(first_url) == urls.origin(url):
        return SAME_ORIGIN
    if urls.site(first_url) == urls.site(url):
        return SAME_SITE
    return CROSS_SITE


def headers(url, first_url, hop, browsing, cookie='', ranged=False):
    """Заголовки запроса по профилю → словарь в порядке профиля (клиент `net` сохраняет порядок; `Host` ставит он).
    Пустое после подстановки — не ставится; пустое в самом профиле — место заголовка «кто я» (значение ставит `net`)."""
    profile = state.SETTINGS.browser.profiles[state.SETTINGS.browser.profile]
    values = {'accept_language': accept_language(browsing.language),
              'sec_fetch_site': fetch_site(first_url, url, hop),
              'accept_encoding': IDENTITY if ranged else COMPRESSED,
              # браузер на переадресации `Referer` не меняет: тот, с которым начали, или никакого
              'referer': browsing.referer,
              'cookie': cookie}
    out = {}
    for name, template in profile.headers:
        value = template.format_map(values).strip()
        if value or not template:
            out[name] = value
    return out

