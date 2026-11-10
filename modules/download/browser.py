# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Профиль браузера (решения владельца 07.11 и 09.11; ТЗ `TZ_download_browser_like_2026-11-09`): модуль скачивания
говорит с сайтами, как обычный Chrome на компьютере, — сайты с защитой от роботов реже режут запрос из двух заголовков
с самоназванием клиента.

Профиль — ДАННЫЕ в настройках (`[browser.profiles.<имя>].headers`): список пар «имя, значение» в порядке браузера
(порядок — часть отпечатка, поэтому список, а не таблица). Подстановки в значениях — то, что модуль знает только в
момент запроса:
- `{chrome}` — версия Chrome — та, которой представляется соединение `net` (публичная функция `net_chrome_version`;
  решение владельца 10.11 В1: одна правда — сайты сличают `User-Agent` и `sec-ch-ua` с отпечатком соединения);
- `{sec_ch_ua}` — список марок `sec-ch-ua` для этой версии (`sec_ch_ua`: как его строит Chromium — марка-обманка
  и порядок марок зависят от версии);
- `{accept_language}` — язык (аргумент `language` тула, иначе `[browser].language`; `system` — язык системы);
- `{sec_fetch_site}` — `none` у первого запроса (адрес «набран руками»), дальше по цепочке переадресаций —
  `same-origin` / `same-site` / `cross-site` относительно первого адреса (так считает браузер);
- `{accept_encoding}` — `gzip, deflate, br` (распаковку модуль делает сам, `br` — копией распаковщика brotli
  `lib/chromewire`; решение владельца 10.11 В6), у запроса диапазона — `identity` (как Chrome);
- `{referer}`, `{cookie}` — пусто — заголовок не ставится вовсе.
Заголовок, которого профиль не назвал, модуль сам не добавляет; сверх профиля — только служебные (`Range`), в конце.

Профиль `auto` — по ОС машины (атомарный акт `sys.platform`): `chrome_windows` / `chrome_macos` / `chrome_linux`.

Каким соединением ходить — `[browser].connection` (`chrome` — «как Chrome», `stdlib` — обычное; аргумент `wire` актов
`net.http_client.*`): что говорить — забота модуля скачивания, как соединяться — `net`."""
import dataclasses

from kernel.acts.names import PLATFORM_ACT_NAME
from kernel.modules import FUNCTION_ATOMIC
from modules.download import state, texts, urls
from modules.download.common import Refusal

AUTO = 'auto'
SYSTEM = 'system'
BY_SYSTEM = {'Windows': 'chrome_windows', 'Darwin': 'chrome_macos'}
FALLBACK_PROFILE = 'chrome_linux'
LANGUAGE_VARIABLE = 'kernel_language'
FIRST = 'none'
SAME_ORIGIN = 'same-origin'
SAME_SITE = 'same-site'
CROSS_SITE = 'cross-site'
COMPRESSED = 'gzip, deflate, br'
#: Модуль-поставщик соединения и его публичная функция «версия Chrome соединения» (атомарная).
NET = 'net'
CHROME_VERSION = 'net_chrome_version'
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


def _profile_name():
    name = state.SETTINGS.browser.profile
    if name != AUTO:
        return name
    system = state.CTX.kernel_get_act_atomic(PLATFORM_ACT_NAME).run().value.system
    return BY_SYSTEM.get(system, FALLBACK_PROFILE)


def chrome_version():
    """Версия Chrome соединения `net` (обязательная процедура вызова публичной функции, навык `modules` §9): `net` —
    жёсткая зависимость, но мог быть выгружен или быть старым — тогда честный отказ скачивания."""
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic(NET) or not any(
            info.name == CHROME_VERSION and info.function_class == FUNCTION_ATOMIC
            for info in ctx.kernel_get_module_public_functions_atomic(NET)):
        raise Refusal(texts.text('no_chrome_version', function=CHROME_VERSION))
    return ctx.kernel_call_module_function_atomic(NET, CHROME_VERSION)


#: Марка-обманка `sec-ch-ua` (Chromium, `GetGreasedUserAgentBrandVersion`; решение владельца 10.11): символы имени
#: `Not?A?Brand`, её версии и порядок трёх марок выбираются по основной версии — у каждой версии Chrome своя строка.
GREASE_CHARS = (' ', '(', ':', '-', '.', '/', ')', ';', '=', '?', '_')
GREASE_VERSIONS = ('8', '99', '24')
#: Перестановки (место обманки, место `Chromium`, место `Google Chrome`) по `версия % 6`.
BRAND_ORDERS = ((0, 1, 2), (0, 2, 1), (1, 0, 2), (1, 2, 0), (2, 0, 1), (2, 1, 0))


def sec_ch_ua(version):
    """Значение `sec-ch-ua` Chrome этой основной версии: `"Not:A-Brand";v="8", "Chromium";v="156", "Google
    Chrome";v="156"` для 156."""
    grease = (f'Not{GREASE_CHARS[version % len(GREASE_CHARS)]}A'
              f'{GREASE_CHARS[(version + 1) % len(GREASE_CHARS)]}Brand')
    brands = ((grease, GREASE_VERSIONS[version % len(GREASE_VERSIONS)]), ('Chromium', str(version)),
              ('Google Chrome', str(version)))
    places = [None] * len(brands)
    for brand, place in zip(brands, BRAND_ORDERS[version % len(BRAND_ORDERS)]):
        places[place] = brand
    return ', '.join(f'"{name}";v="{value}"' for name, value in places)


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
    Пустое после подстановки — не ставится."""
    profile = state.SETTINGS.browser.profiles[_profile_name()]
    version = chrome_version()
    values = {'chrome': str(version), 'sec_ch_ua': sec_ch_ua(version),
              'accept_language': accept_language(browsing.language),
              'sec_fetch_site': fetch_site(first_url, url, hop),
              'accept_encoding': IDENTITY if ranged else COMPRESSED,
              # браузер на переадресации `Referer` не меняет: тот, с которым начали, или никакого
              'referer': browsing.referer,
              'cookie': cookie}
    out = {}
    for name, template in profile.headers:
        value = template.format_map(values).strip()
        if value:
            out[name] = value
    return out


def profile_names(settings):
    """Имена профилей, которые обязаны быть в настройках при выбранном профиле (для проверки при загрузке)."""
    name = settings.browser.profile
    return tuple(sorted(set(BY_SYSTEM.values()) | {FALLBACK_PROFILE})) if name == AUTO else (name,)
