# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Заголовки «кто я» соединения «как Chrome» (решение владельца 10.11 по письму сессии канона): `User-Agent`,
`sec-ch-ua`, `sec-ch-ua-mobile`, `sec-ch-ua-platform` обязаны совпадать с отпечатком соединения, поэтому их значения
ставит `net` — из профиля либы `microbrowsing`, который реально уходит в сеть (версия и платформа). Потребитель
(`download`) владеет смыслом запроса и порядком заголовков: заголовок «кто я» стоит там, где его поставил
вызывающий, — значение заменяется; не поставил — `net` ставит его в начало, в порядке Chrome.

Чистые функции: ни мира, ни состояния."""
import re

from modules.net.lib import microbrowsing

#: Заголовки «кто я» в порядке Chrome (имена — в нижнем регистре).
NAMES = ('sec-ch-ua', 'sec-ch-ua-mobile', 'sec-ch-ua-platform', 'user-agent')
#: Как пишет имя каждого заголовка Chrome по HTTP/1.1 (в HTTP/2 имена — строчные).
SPELLING = {'sec-ch-ua': 'sec-ch-ua', 'sec-ch-ua-mobile': 'sec-ch-ua-mobile', 'sec-ch-ua-platform': 'sec-ch-ua-platform',
            'user-agent': 'User-Agent'}
#: Платформа профиля (`chrome-156-windows` → `windows`) → значение `sec-ch-ua-platform` и система в `User-Agent`.
PLATFORMS = {
    'windows': ('"Windows"', 'Windows NT 10.0; Win64; x64'),
    'macos': ('"macOS"', 'Macintosh; Intel Mac OS X 10_15_7'),
    'linux': ('"Linux"', 'X11; Linux x86_64'),
}
#: Марка-обманка `sec-ch-ua` (Chromium, `GetGreasedUserAgentBrandVersion`): символы имени `Not?A?Brand`, её версия и
#: порядок трёх марок выбираются по основной версии — у каждой версии Chrome своя строка.
GREASE_CHARS = (' ', '(', ':', '-', '.', '/', ')', ';', '=', '?', '_')
GREASE_VERSIONS = ('8', '99', '24')
#: Перестановки (место обманки, место `Chromium`, место `Google Chrome`) по `версия % 6`.
BRAND_ORDERS = ((0, 1, 2), (0, 2, 1), (1, 0, 2), (1, 2, 0), (2, 0, 1), (2, 1, 0))

_PROFILE = re.compile(r'chrome-(\d+)-([a-z]+)$')


def profile_identity(name=None):
    """`(основная версия, платформа)` профиля либы (`chrome-156-windows` → `(156, 'windows')`)."""
    name = microbrowsing.PROFILE_CHROME.name if name is None else name
    found = _PROFILE.match(name)
    if found is None or found.group(2) not in PLATFORMS:
        raise ValueError(f'имя профиля microbrowsing не «chrome-<версия>-<платформа>»: {name!r}')
    return int(found.group(1)), found.group(2)


def sec_ch_ua(version):
    """Значение `sec-ch-ua` Chrome этой основной версии (для 156 — `"Not:A-Brand";v="8", "Chromium";v="156",
    "Google Chrome";v="156"`)."""
    grease = (f'Not{GREASE_CHARS[version % len(GREASE_CHARS)]}A'
              f'{GREASE_CHARS[(version + 1) % len(GREASE_CHARS)]}Brand')
    brands = ((grease, GREASE_VERSIONS[version % len(GREASE_VERSIONS)]), ('Chromium', str(version)),
              ('Google Chrome', str(version)))
    places = [None] * len(brands)
    for brand, place in zip(brands, BRAND_ORDERS[version % len(BRAND_ORDERS)]):
        places[place] = brand
    return ', '.join(f'"{brand}";v="{value}"' for brand, value in places)


def values(name=None):
    """Значения заголовков «кто я» профиля: имя в нижнем регистре → значение."""
    version, platform = profile_identity(name)
    platform_hint, system = PLATFORMS[platform]
    return {'sec-ch-ua': sec_ch_ua(version), 'sec-ch-ua-mobile': '?0', 'sec-ch-ua-platform': platform_hint,
            'user-agent': f'Mozilla/5.0 ({system}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{version}.0.0.0 '
                          f'Safari/537.36'}


def rewrite(fields, name=None):
    """Поля запроса `{имя в нижнем регистре: (имя как дано, значение)}` в порядке вызывающего → те же поля, где
    значения заголовков «кто я» — профиля; недостающие — в начале, в порядке Chrome."""
    truth = values(name)
    missing = {key: (SPELLING[key], truth[key]) for key in NAMES if key not in fields}
    out = dict(missing)
    for key, (given, value) in fields.items():
        out[key] = (given, truth[key]) if key in truth else (given, value)
    return out
