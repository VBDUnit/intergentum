# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Извлекатель веб-страниц (арх universal_access §6, §9; ТЗ `TZ_modules_web_access` §0): HTML → основной текст
markdown'ом — своя либа модуля `html_to_md` (поставка владельца 0.4.0; вердикт v26.53-p «обнаружение основного
контента — своя библиотека модуля»).

Имя — по конвенции извлекателей (`converter_<тип>_extract`, v26.139): `converter_text_html_extract` и для XHTML
`converter_application_xhtml_xml_extract`; немаршрутизируемые — их зовёт по имени `open`/`fetch`.

Исполнение — только в пуле воркеров: чужая страница — недоверенный вход, разбор чистым Python на большой странице
длится секунды; упавший разбор не роняет процесс системы. Либа к внешнему миру не обращается (`extract` без
`images_mode="local"` к двери хоста не ходит — письмо сессии либы 03.11), поэтому двери хоста модуль не ставит.

Параметры — конвенция владельца 03.11 (ТЗ §3.6) и адрес источника:
- `with_images` — оставлять ли в тексте ссылки на картинки страницы (`images_mode` `keep` / `drop`); сами картинки
  извлекатель не качает — в пуле нет актов;
- `max_images` — потолок ссылок на картинки;
- `base_url` — адрес страницы: относительные ссылки становятся абсолютными;
- `encoding` — заголовок `Content-Type` сервера целиком (с `charset`; ТЗ починки `fetch` 06.11): кодировка байтов,
  которую сервер назвал только в заголовке (`html_to_md.extract(encoding_hint=…)`; для текста не нужна).

Вход — текстовый чанк (страница, раскодированная модулем скачивания) или бинарный (файл с диска; кодировку либа
определяет сама). Выход — один текстовый чанк `text/markdown`; основное содержимое не выделилось — всё тело страницы;
пусто и там — пустой выход. Страница переадресует (поставка либы 0.5.0, письмо 06.11) — на чанке мета
`redirect_url` с адресом (текста может не быть — тогда чанк пустой, но несёт адрес)."""
import dataclasses

from kernel.entities.chunks import TextChunk
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.multimodal import EXECUTION_POOL_ONLY, AsyncSingleShotSession, Converter, Field

HTML = 'text/html'
XHTML = 'application/xhtml+xml'
MARKDOWN = 'text/markdown'
#: Предел времени в худшем случае (арх 043): либа — около 50 мкс на элемент (письмо сессии либы 03.11), страница в
#: 32 МБ на пределе входа либы — порядка минуты на типовой машине.
EXTRACT_DURATION = 119.0
#: Адрес, куда страница переадресует (`Result.redirect_url` либы 0.5.0: `meta refresh`; у страницы без текста ещё
#: `canonical` / `og:url` на другой сайт или путь и простая переадресация скриптом) — полулокальная мета модуля на
#: чанке результата; `fetch` показывает агенту плашкой (`extract.py`).
REDIRECT_KEY = 'redirect_url'
KEEP = 'keep'
DROP = 'drop'


class HtmlExtractSession(AsyncSingleShotSession):
    """Страница → markdown основного содержимого (сторона без ядра: класс находят по пути и процесс, и воркер)."""

    async def process(self, input, parameters):
        from modules.universal_access.lib import html_to_md
        if isinstance(input, TextChunk):
            source = input.text
        else:
            source = bytes(await input.read_all_async())
        options = html_to_md.ExtractOptions(images_mode=KEEP if parameters['with_images'] else DROP,
                                            max_images=max(0, int(parameters['max_images'])))
        hint = parameters['encoding'] or None
        result = html_to_md.extract(source, base_url=parameters['base_url'], options=options, encoding_hint=hint)
        redirect = result.redirect_url
        if not result.markdown.strip():
            # Основное содержимое не выделилось (короткая страница, заглушка SPA) — всё тело страницы: слово лучше,
            # чем пустой ответ (`extract_main=False` — режим либы «весь <body>»).
            options = dataclasses.replace(options, extract_main=False)
            result = html_to_md.extract(source, base_url=parameters['base_url'], options=options, encoding_hint=hint)
            redirect = redirect or result.redirect_url
        if not result.markdown.strip() and not redirect:
            return []
        chunk = TextChunk(result.markdown if result.markdown.strip() else '', type_hint=MARKDOWN)
        if redirect:
            chunk.meta.set(AREA_SEMILOCAL, REDIRECT_KEY, redirect)
        return [chunk]


def effectors(normalize, max_images):
    """Паспорта извлекателя: HTML и XHTML, параметры по конвенции; `max_images` — умолчание из настроек модуля."""
    parameters = (Field('with_images', 'bool', default=False), Field('max_images', 'int', default=int(max_images)),
                  Field('base_url', 'str', default=''), Field('encoding', 'str', default=''))
    return [Converter(name=f'converter_{normalize(hint)}_extract', session=HtmlExtractSession,
                      pairs=((hint, MARKDOWN),), parameters=parameters, lossy=True, routable=False,
                      execution=EXECUTION_POOL_ONLY, cost=100, max_duration=EXTRACT_DURATION)
            for hint in (HTML, XHTML)]
