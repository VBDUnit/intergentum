# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Провайдер поиска DuckDuckGo — стоковый и ЭТАЛОН: по этому файлу пишутся новые провайдеры (арх search, справблок
§2, §4; ТЗ §1.4). Читается сверху вниз как инструкция.

=== Что такое провайдер ===

Один файл — один провайдер. Имя провайдера — имя файла без `.py` (здесь — `duckduckgo`). Файл лежит либо в
`modules/search/providers/` (стоковые), либо в `.search/` папки ЛЮБОГО модуля (провайдер, который модуль привёз с
собой, — например, поиск по корпоративной вики). Модуль поиска сам находит такие файлы, когда все модули загружены.

Обязательное в файле — одна асинхронная функция:

    async def search(ctx, query) -> list[пункт]

Необязательное:
- `accepts` — кортеж типов чанков запроса, которые провайдер понимает. Нет его — `("text/plain",)`: только текст. Типы — вида MIME, как у
  маршрутизатора эффекторов (текстовый чанк — `text/plain`, картинка — `image/png`). Модуль
  сам сверит чанки запроса с этим перечнем; чужой тип он попробует сконвертировать (маршрутизатор эффекторов), а не
  сможет — откажет агенту с перечнем того, что провайдер принимает. До `search` неподходящее не доезжает.
- `DESCRIPTION` — строка: что ищет провайдер (видна в перечне провайдеров).

=== Что приходит ===

`query` — объект запроса:
- `query.chunks` — чанки запроса (обычно один текстовый); `query.text()` — их текст через пробел;
- `query.params` — словарь параметров: `max_results` (сколько хочет вызывающий; обрезает модуль, провайдеру можно
  не стараться), `lang` (язык или регион), `fetch_previews` (тянуть ли миниатюры; по умолчанию нет), `safe`, а также
  что угодно провайдер-специфичное.

`ctx` — дверь провайдера в систему (НЕ контекст модуля):
- `await ctx.run_act_async(имя_акта, *аргументы)` — ЕДИНСТВЕННЫЙ способ ходить наружу. Сеть — акт
  `net.http_client.request(method, url, headers, body)` → `{status, headers, body}` (модуль `net`); файлы, базы — акты
  своих доменов. Напрямую `socket`, `urllib`, `open` — нельзя: ломается надзор актов и маскирование секретов;
- `ctx.settings` — своя секция `[providers.<имя>]` настроек модуля поиска (словарь);
- `ctx.http.user_agent`, `ctx.http.max_redirects` — общие правила HTTP модуля;
- `ctx.limits.preview_max_bytes`, `ctx.limits.query_max_chars` — потолки модуля;
- `await ctx.secret_async('api_key')` — ключ API из защищённых настроек (поле секции, размеченное секретом);
  передавать только в заголовках акта: аргумент `headers` у HTTP-акта секретный, в лентах ключ не появится;
- `ctx.text_chunk(текст)`, `ctx.binary_chunk(байты, type_hint=…, extension=…)`, `ctx.item(url, chunks, rank=…,
  extra=…)` — из чего собирать выдачу;
- `raise ctx.refused('причина')` — отказ с понятной причиной.

=== Что вернуть ===

Список пунктов `ctx.item(url, chunks, rank=…, extra=…)`. Конвенция чанков пункта: ПЕРВЫЙ текстовый чанк — заголовок,
следующие текстовые — аннотация, бинарные — миниатюры (только если `fetch_previews`). Ничего не нашлось — пустой
список: это честное «искал и не нашёл».

=== Чего НЕ делать ===

- Пустой список вместо отказа. Если искать НЕ ПОЛУЧИЛОСЬ (капча, блокировка, страница не узнана, сервер ответил
  ошибкой) — `raise ctx.refused('…')`: агент увидит причину, а не «ничего не нашлось», и не пойдёт искать иначе по
  ложному следу.
- Оповещения, печать, логи. Провайдер бросает исключение — модуль сам доложит оператору (`search.provider_error`).
- Свои сроки ожидания. Срок вызова провайдера держит модуль (`[search].provider_timeout_s`).
- Состояние между вызовами (кеши, сессии в переменных файла). Провайдер — без состояния.
- Импорт модуля поиска или другого модуля. Всё нужное — в `ctx`. Стандартная библиотека Python — можно, если она не
  ходит наружу (`html.parser` — да, `urllib` — нет: он дверь в сеть). Регулярные выражения — только статичные
  шаблоны из этого файла, никогда — собранные из запроса.

=== Как устроен DuckDuckGo ===

HTML-выдача без JavaScript (`https://html.duckduckgo.com/html/?q=…`), GET. Пункт выдачи — блок `div.result`; в нём
ссылка-заголовок `a.result__a`, видимый адрес `a.result__url`, аннотация `.result__snippet`. Ссылки ведут через
переадресатор DuckDuckGo `//duckduckgo.com/l/?uddg=<настоящий адрес>&rut=…` — раскрываем. Рекламные блоки
(`result--ad`, ссылки `y.js`) пропускаем. Пустая выдача — `div.no-results`. Подозрение на робота — страница-заглушка
с формой проверки (`anomaly-modal`, `challenge-form`, фраза «bots use DuckDuckGo too») или ответ 202/403/429:
это отказ, не пустой список. Переадресации HTTP (301/302/303/307/308) HTTP-акт не проходит — проходим сами, не больше
`ctx.http.max_redirects`; переход не на http(s) — отказ.

Соединение (решение владельца 10.11, трасса warbler: страница выдачи отдавала капчу клиенту с самоназванием
программы, а тот же адрес, открытый соединением «как Chrome», — выдачу): по умолчанию `[providers.duckduckgo].wire =
"chrome"` — акт `net` идёт соединением с отпечатком Chrome и сам ставит заголовки «кто я» (`User-Agent`, `sec-ch-ua*`);
провайдер отмечает только их места (пустые значения) и говорит остальное, как браузер, открывший страницу. Тело
сжатием `gzip`/`deflate` просим, как браузер, и распаковываем сами (`zlib` stdlib: наружу не ходит). `stdlib` —
прежний путь: обычное соединение и самоназвание `[http].user_agent`."""
import html.parser
import zlib

#: Принимает только текст (картинку DuckDuckGo в запросе не понимает) — так и объявлено.
accepts = ('text/plain',)
DESCRIPTION = 'DuckDuckGo web search (HTML results page, no API key)'

#: Акт HTTP-клиента модуля `net` (арх net §10): `(method, url, headers, body)` → `{status, headers, body}`.
HTTP_REQUEST = 'net.http_client.request'
#: Коды переадресации HTTP (RFC 9110 §15.4), которые проходим сами; `Location` — куда.
REDIRECTS = (301, 302, 303, 307, 308)
#: Коды, которыми DuckDuckGo отвечает подозреваемому роботу (202 — страница проверки вместо выдачи; 403, 429 —
#: отказ и «слишком часто»). Это отказ с причиной, а не пустая выдача.
BLOCKED_STATUSES = (202, 403, 429)
#: Признаки страницы-заглушки «вы робот» в разметке (форма проверки DuckDuckGo) — статичные строки, без регулярок.
BLOCK_MARKERS = ('anomaly-modal', 'challenge-form', 'bots use duckduckgo too', '/anomaly.js')
#: Параметр `kp` DuckDuckGo — безопасный поиск: строгий, умеренный (умолчание сервиса), выключен.
SAFE_LEVELS = {'strict': '1', 'moderate': '-1', 'off': '-2'}
#: Символы, которые в адресе формы идут как есть (RFC 3986 «unreserved»); пробел — `+` (application/x-www-form-urlencoded).
_UNRESERVED = frozenset('ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~')
_HEX = '0123456789abcdefABCDEF'
#: Соединение «как Chrome» (аргумент `wire` HTTP-акта `net`): «кто я» ставит `net`, здесь — только места.
CHROME = 'chrome'
WIRES = ('chrome', 'stdlib')
#: Заголовки перехода Chrome на страницу выдачи — в его порядке; пустое значение — место заголовка «кто я».
CHROME_HEADERS = (('sec-ch-ua', ''), ('sec-ch-ua-mobile', ''), ('sec-ch-ua-platform', ''),
                  ('Upgrade-Insecure-Requests', '1'), ('User-Agent', ''),
                  ('Accept', 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,'
                             '*/*;q=0.8,application/signed-exchange;v=b3;q=0.7'),
                  ('Sec-Fetch-Site', 'none'), ('Sec-Fetch-Mode', 'navigate'), ('Sec-Fetch-User', '?1'),
                  ('Sec-Fetch-Dest', 'document'), ('Accept-Encoding', 'gzip, deflate'))
#: Потолок распакованной страницы выдачи, байт: выдача — сотни килобайт; больше — не выдача, а бомба.
MAX_PAGE = 8 << 20


async def search(ctx, query):
    # Шаг 1. Текст запроса. Бинарных чанков здесь быть не может: `accepts = ('text/plain',)`, модуль их не пропустит.
    text = query.text()
    if not text:
        raise ctx.refused('DuckDuckGo needs query text')

    # Шаг 2. Свои настройки — из `ctx.settings` (секция `[providers.duckduckgo]`); умолчаний в коде не держим.
    endpoint = ctx.settings.get('endpoint')
    if not isinstance(endpoint, str) or not endpoint.startswith(('https://', 'http://')):
        raise ctx.refused('[providers.duckduckgo].endpoint is not set to an http(s) address')
    fields = {'q': text}
    region = _region(query.params.get('lang'), ctx.settings.get('regions') or {})
    if region:
        fields['kl'] = region
    safe = query.params.get('safe')
    if safe in SAFE_LEVELS:
        fields['kp'] = SAFE_LEVELS[safe]
    url = endpoint + ('&' if '?' in endpoint else '?') + _form(fields)

    # Шаг 3. Запрос актом. Заголовки — секретный аргумент акта (здесь секретов нет, но у провайдера с ключом API
    # ключ шёл бы именно сюда). Соединение — `wire` своей секции: «как Chrome» — заголовки браузера (места «кто я»
    # пустые: их ставит `net`), обычное — самоназвание программы и тело без сжатия.
    wire = ctx.settings.get('wire') or CHROME
    if wire not in WIRES:
        raise ctx.refused(f'[providers.duckduckgo].wire is one of {WIRES}, got {wire!r}')
    if wire == CHROME:
        headers = dict(CHROME_HEADERS)
        headers['Accept-Language'] = _accept_language(query.params.get('lang'))
    else:
        headers = {'User-Agent': ctx.http.user_agent, 'Accept': 'text/html', 'Accept-Encoding': 'identity'}
    response = await _get(ctx, url, headers, wire)
    response['body'] = _unpacked(ctx, response)

    # Шаг 4. Ответ: заглушка «робот» — отказ; иной не-200 — отказ с кодом; 200 — разбор.
    page = _decode(response)
    if response['status'] in BLOCKED_STATUSES or _blocked(page):
        raise ctx.refused('DuckDuckGo answered with a bot check page (captcha) instead of results; try later '
                          'or use another provider')
    if response['status'] != 200:
        raise ctx.refused(f'DuckDuckGo answered HTTP {response["status"]}')
    parser = _ResultsParser()
    parser.feed(page)
    parser.close()

    # Шаг 5. Пустая выдача — честное «не нашлось», но только если страница сама так сказала. Ни пунктов, ни отметки
    # «нет результатов» — страница не узнана (сменилась разметка, подсунули чужую) — это отказ, а не пустота.
    if not parser.items:
        if parser.no_results:
            return []
        raise ctx.refused('the DuckDuckGo page was not recognized: no results and no «no results» mark')

    # Шаг 6. Пункты: настоящий адрес из переадресатора, заголовок первым текстовым чанком, аннотация вторым.
    # Миниатюр HTML-выдача не даёт — `fetch_previews` честно отмечаем в `extra`.
    extra = {'previews': 'not supported by this provider'} if query.params.get('fetch_previews') else {}
    items, seen = [], set()
    for title, href, snippet in parser.items:
        target = _unwrap(href, url)
        if target is None or target in seen:
            continue
        seen.add(target)
        chunks = [ctx.text_chunk(title)] + ([ctx.text_chunk(snippet)] if snippet else [])
        items.append(ctx.item(target, chunks, rank=len(items) + 1, extra=extra))
    return items


def _accept_language(lang):
    """`Accept-Language` браузера: язык запроса (`ru`, `de-ch`) первым, затем язык без региона и английский, веса по
    убыванию; нет языка — английский."""
    if not isinstance(lang, str) or not lang.strip() or not all(ch.isalnum() or ch in '-_' for ch in lang.strip()):
        lang = 'en-US'
    tag = lang.strip().replace('_', '-')
    tags = [tag]
    for extra in (tag.split('-')[0].lower(), 'en-US', 'en'):
        if extra.lower() not in (known.lower() for known in tags):
            tags.append(extra)
    return ','.join([tags[0]] + [f'{name};q={max(1, 9 - index) / 10:.1f}' for index, name in enumerate(tags[1:])])


def _unpacked(ctx, response):
    """Тело без сжатия передачи (`gzip`/`deflate` — просили сами; HTTP-акт тело не распаковывает). Битое — отказ."""
    encoding = response['headers'].get('content-encoding', '').strip().lower()
    body = response['body']
    if encoding in ('', 'identity'):
        return body
    if encoding not in ('gzip', 'x-gzip', 'deflate'):
        raise ctx.refused(f'DuckDuckGo sent the page compressed with {encoding!r}, which was not asked for')
    engines = (16 + zlib.MAX_WBITS,) if encoding != 'deflate' else (zlib.MAX_WBITS, -zlib.MAX_WBITS)
    for wbits in engines:
        engine = zlib.decompressobj(wbits)
        try:
            out = engine.decompress(body, MAX_PAGE)
        except zlib.error:
            continue
        if engine.unconsumed_tail:
            raise ctx.refused(f'the DuckDuckGo page unpacks to more than {MAX_PAGE} bytes')
        return out
    raise ctx.refused('the DuckDuckGo page is compressed but does not unpack')


async def _get(ctx, url, headers, wire):
    """GET с переадресациями: HTTP-акт их не проходит (арх net §10), проходим сами, не больше `max_redirects`."""
    for _hop in range(ctx.http.max_redirects + 1):
        response = await ctx.run_act_async(HTTP_REQUEST, 'GET', url, headers, b'', None, None, None, wire)
        if response['status'] not in REDIRECTS:
            return response
        location = response['headers'].get('location')
        if not location:
            raise ctx.refused(f'HTTP {response["status"]} redirect without a Location header')
        url = _join(url, location.strip())
        if not url.startswith(('https://', 'http://')):
            raise ctx.refused('a redirect leads outside http(s)')
    raise ctx.refused(f'more than {ctx.http.max_redirects} redirects')


def _decode(response):
    """Тело ответа → текст по `charset` заголовка (нет — UTF-8); битые байты — знаком замены, а не падением."""
    charset = 'utf-8'
    for part in response['headers'].get('content-type', '').split(';'):
        name, _, value = part.strip().partition('=')
        if name.strip().casefold() == 'charset' and value.strip():
            charset = value.strip().strip('"')
    try:
        return response['body'].decode(charset, errors='replace')
    except LookupError:                 # незнакомая кодировка в заголовке — UTF-8
        return response['body'].decode('utf-8', errors='replace')


def _blocked(page):
    lowered = page.casefold()
    return any(marker in lowered for marker in BLOCK_MARKERS)


def _region(lang, regions):
    """Язык → регион DuckDuckGo: «xx-yy» — как есть; иначе по таблице настроек; не знаем — без региона."""
    if not isinstance(lang, str) or not lang.strip():
        return None
    lang = lang.strip().casefold()
    if '-' in lang:
        return lang
    region = regions.get(lang)
    return region if isinstance(region, str) and region else None


class _ResultsParser(html.parser.HTMLParser):
    """Разбор выдачи по классам: блок `result` (реклама `result--ad` — мимо), заголовок `result__a` (ссылка и текст),
    аннотация `result__snippet` (текст). Текст элемента собирается до его закрывающего тега: внутри бывают `<b>`."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items = []             # (заголовок, href, аннотация)
        self.no_results = False
        self._ad = False            # текущий блок — реклама
        self._capture = None        # ('title' | 'snippet', тег, глубина вложенности того же тега)
        self._text = []
        self._href = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        classes = (attributes.get('class') or '').split()
        if self._capture is not None:
            if tag == self._capture[1]:
                self._capture = (self._capture[0], tag, self._capture[2] + 1)
            return
        if 'no-results' in classes or 'result--no-result' in classes:
            self.no_results = True
        if 'result' in classes:
            self._ad = 'result--ad' in classes
        if self._ad:
            return
        if 'result__a' in classes:
            self._start('title', tag)
            self._href = attributes.get('href')
        elif 'result__snippet' in classes:
            self._start('snippet', tag)

    def handle_endtag(self, tag):
        if self._capture is None or tag != self._capture[1]:
            return
        kind, name, depth = self._capture
        if depth > 1:
            self._capture = (kind, name, depth - 1)
            return
        self._capture = None
        text = ' '.join(''.join(self._text).split())
        if kind == 'title' and self._href and text:
            self.items.append((text, self._href, ''))
        elif kind == 'snippet' and self.items and not self.items[-1][2]:
            title, href, _ = self.items[-1]
            self.items[-1] = (title, href, text)

    def handle_data(self, data):
        if self._capture is not None:
            self._text.append(data)

    def _start(self, kind, tag):
        self._capture = (kind, tag, 1)
        self._text = []


def _unwrap(href, base):
    """Адрес пункта: переадресатор DuckDuckGo `/l/?uddg=…` → настоящий адрес; реклама (`y.js`) и не-http — `None`."""
    target = _join(base, href.strip())
    rest = target.split('://', 1)[-1]
    host, _, path = rest.partition('/')
    path, _, query = ('/' + path).partition('?')
    if host.endswith('duckduckgo.com'):
        if path.startswith('/y.js'):
            return None
        if path.startswith('/l/'):
            target = _query(query).get('uddg', '')
    return target if target.startswith(('https://', 'http://')) else None


def _join(base, reference):
    """Ссылка относительно адреса страницы (RFC 3986 §5 в нужном объёме): полная, `//хост…`, `/путь`, `путь`."""
    if '://' in reference.split('?', 1)[0]:
        return reference
    scheme, _, rest = base.partition('://')
    if reference.startswith('//'):
        return f'{scheme}:{reference}'
    authority, _, path = rest.partition('/')
    if reference.startswith('/'):
        return f'{scheme}://{authority}{reference}'
    directory = ('/' + path).split('?', 1)[0].rsplit('/', 1)[0]
    return f'{scheme}://{authority}{directory}/{reference}'


def _form(fields):
    """Поля формы → строка запроса (application/x-www-form-urlencoded, UTF-8)."""
    return '&'.join(f'{_quote(name)}={_quote(value)}' for name, value in fields.items())


def _quote(text):
    out = []
    for byte in text.encode('utf-8'):
        char = chr(byte)
        if char in _UNRESERVED:
            out.append(char)
        elif char == ' ':
            out.append('+')
        else:
            out.append(f'%{byte:02X}')
    return ''.join(out)


def _query(query):
    """Строка запроса адреса → словарь (повтор имени — первое значение)."""
    out = {}
    for pair in query.split('#', 1)[0].split('&'):
        if pair:
            name, _, value = pair.partition('=')
            out.setdefault(_unquote(name), _unquote(value))
    return out


def _unquote(text):
    """`%XX` → байты → UTF-8 (битое — знаком замены); `+` — пробел (форма)."""
    out = bytearray()
    index = 0
    while index < len(text):
        char = text[index]
        pair = text[index + 1:index + 3]
        if char == '%' and len(pair) == 2 and pair[0] in _HEX and pair[1] in _HEX:
            out.append(int(pair, 16))
            index += 3
            continue
        out += b' ' if char == '+' else char.encode('utf-8')
        index += 1
    return out.decode('utf-8', errors='replace')
