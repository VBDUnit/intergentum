# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Извлечение (арх §5–§6, справблок §3; ТЗ §3.4; ТЗ починки `fetch` 06.11): добытые байты → эффектор разбора
контейнера `043` → единицы-чанки.

Тип — по байтам дверью распознавания ядра (`kernel_detect_content_type_or_ambiguity_async`; подсказка — только если
байты не распознаны: подсказка не тип); у текстового чанка — его подсказка (распознаватели типов — по байтам). Имя
извлекателя — по конвенции, без сканов реестра: `converter_<kernel_normalize_type_hint_atomic(тип)>_extract`; есть —
цепочка из одного звена (`kernel_build_chain_atomic`), вход — чанк с подсказкой своего типа (эффекторы принимают вход
по подсказке: копия на том же блоке, байты не копируются); нет — чанк как есть, плашка и INFO
`universal_access.no_extractor`. Текст без подсказки и текстовый `text/plain` — единица: как есть, без плашки.

Выбор извлекателя: тип распознан по байтам — его извлекатель; не распознан, но у подсказки извлекатель есть (страница
`text/html` вложением от скачивания, `.html` с диска) — ему; только если извлекателя нет — «байты, похожие на текст,
— текстом» (кодировка — `charset` сервера, иначе определитель ядра).

Единица или неподдержанный контейнер (концепт: «единицы не трогаются»; «формат без эффектора — как есть + плашка»)
различаются без знания форматов: бинарный чанк, чей тип распознан по байтам (какой-то модуль контента его знает), а
извлекателя у типа нет, — единица (картинка, звук): как есть, без плашки; тип не распознан никем — «формат не
поддержан установленными модулями»: плашка и оповещение. У текста распознавания по байтам нет — судит подсказка: не
простой текст и извлекателя нет — плашка и оповещение.

**Сведения сервера** (решения владельца 06.11; реестр 120): модуль скачивания кладёт в мету кусков тела `content_type`
(заголовок `Content-Type` как есть, с `charset`) и `content_encoding` (сжатие при передаче). Сжатое при передаче
распаковывается **эффектором распаковки по конвенции имён** — тот же `converter_<тип>_extract` по типу байт (gzip —
у модуля архивов: в пуле, защита от бомб — его либы); распакованное получает тип сервера и идёт дальше обычным путём.
Слоёв не больше, чем названо в `content_encoding`; распаковать нечем — как есть с плашкой. Кодировку сервера получает
извлекатель, если объявил параметр `encoding`.

Параметры извлекателю — конвенция владельца 03.11 (ТЗ §3.6): `with_images` (bool) и `max_images` (int); `base_url` и
`encoding` — сверх неё; передаются только те, что объявлены в паспорте эффектора (лишний ключ параметров — ошибка
исполнения). Извлекатель вернул пусто из непустого входа — плашка «текста нет» (страница на скрипте, переадресация);
страница переадресует (мета `redirect_url` на чанке результата; либа `html_to_md` 0.5.0) — плашка с адресом вместо неё:
агент сходит туда сам."""
import codecs
import email.message

from kernel.entities.chunks import TextChunk
from kernel.entities.meta import AREA_GLOBAL
from kernel.notifications import SEVERITY_INFO
from modules.universal_access import state, texts

NO_EXTRACTOR = 'universal_access.no_extractor'
PLAIN = 'text/plain'
WITH_IMAGES = 'with_images'
MAX_IMAGES = 'max_images'
#: Адрес источника — извлекателю веб-страниц для абсолютных ссылок (объявлен — получит; HTML-извлекатель модуля).
BASE_URL = 'base_url'
#: `Content-Type` сервера целиком (с `charset`) — извлекателю, объявившему параметр (HTML-извлекатель модуля).
ENCODING = 'encoding'
#: Сведения сервера в мете кусков тела (реестр 120; пишет модуль скачивания).
CONTENT_TYPE_KEY = 'content_type'
CONTENT_ENCODING_KEY = 'content_encoding'
#: Адрес переадресации страницы — полулокальная мета модуля на чанке результата своего извлекателя HTML.
REDIRECT_KEY = 'redirect_url'
TEXT_FAMILY = 'text/'
#: Образец для определителя кодировки ядра — до 2 КБ (`kernel_detect_text_encoding_non_atomic`).
SAMPLE_BYTES = 2048
ZERO = 0


def extractor_name(content_type):
    return f'converter_{state.CTX.kernel_normalize_type_hint_atomic(content_type)}_extract'


def _server_facts(chunk):
    """`(Content-Type сервера или '', способы сжатия при передаче)` из меты куска."""
    found, server_type = chunk.meta.find_visible(CONTENT_TYPE_KEY)
    server_type = server_type if found and isinstance(server_type, str) else ''
    found, encoding = chunk.meta.find_visible(CONTENT_ENCODING_KEY)
    layers = tuple(part.strip() for part in encoding.split(',') if part.strip()) \
        if found and isinstance(encoding, str) else ()
    return server_type, layers


def _media_type(server_type):
    """Тип без параметров в нижнем регистре или `None`."""
    if not server_type:
        return None
    message = email.message.Message()
    message['content-type'] = server_type
    return message.get_content_type()


def _charset(server_type):
    """Кодировка из `Content-Type` сервера, если Python её знает; иначе `None`."""
    if not server_type:
        return None
    message = email.message.Message()
    message['content-type'] = server_type
    name = message.get_content_charset()
    try:
        return codecs.lookup(name).name if name else None
    except LookupError:
        return None


async def content_type_of(chunk):
    """`(тип, распознан ли по байтам)`: текстовый — подсказка (`None` — простой текст); бинарный — по байтам, не
    распознан — подсказка."""
    hint = (chunk.type_hint or '').strip().casefold() or None
    if isinstance(chunk, TextChunk):
        return hint, False
    detection = await state.CTX.kernel_detect_content_type_or_ambiguity_async(chunk, chunk.extension)
    return detection.content_type or hint, detection.content_type is not None


def _parameters(effector, multimodal, base_url, server_type, source_sections=False):
    wanted = {WITH_IMAGES: bool(multimodal), MAX_IMAGES: int(state.SETTINGS.multimodal.max_images),
              BASE_URL: base_url, ENCODING: server_type}
    if source_sections:
        if 'source_sections' in effector.parameters.names:
            wanted.update(source_sections=True, part='content', format='markdown', indexed=False, hidden='ignore')
    declared = effector.parameters.names
    return {name: value for name, value in wanted.items() if name in declared}


def _typed(chunk, content_type):
    if (chunk.type_hint or '').casefold() == content_type:
        return chunk
    return state.CTX.kernel_copy_chunk_atomic(chunk, type_hint=content_type)


async def _as_text(chunk, cap, charset):
    """Нераспознанные байты, похожие на текст, → текстовый чанк (первые `cap` байт); не текст — `None`. Признак
    двоичного — нулевой байт в образце (в тексте однобайтовых кодировок и UTF-8 его не бывает; UTF-16/32 с BOM
    распознаёт определитель ядра); кодировка — `charset` сервера, иначе определитель ядра по образцу."""
    ctx = state.CTX
    sample = bytes(await chunk.read_async(0, min(chunk.size, SAMPLE_BYTES)))
    if charset is not None:
        codec, sure = charset, charset.startswith(('utf_16', 'utf_32'))
    else:
        found = ctx.kernel_detect_text_encoding_non_atomic(sample)
        codec, sure = (found[0], found[1] >= 1.0) if found else (None, False)
    if codec is None or (ZERO in sample and not sure):
        return None
    data = bytes(await chunk.read_async(0, min(chunk.size, cap)))
    return TextChunk(codecs.decode(data, codec, errors='replace'))


def _failure(content_type, error):
    return texts.text('extract_failed', type=content_type,
                      error=str(error).splitlines()[0][:300] if str(error) else type(error).__name__)


async def _run(name, chunk, content_type, parameters):
    """Один извлекатель → `(список чанков, ошибка | None)`. Сбой извлекателя (битый или обрезанный файл, поломка
    эффектора) ядро уже доложило на своей границе (`effector_error` с модулем-владельцем; негодный вход —
    `EffectorInputError` — не докладывается); исключение приходит вызывающему с сохранённым типом тела — какого класса,
    знает только эффектор. Пачка из-за одного источника не падает (справблок §4): источник уходит как есть с плашкой и
    причиной. Отмена (`CancelledError`) сюда не попадает — она не `Exception`."""
    chain = state.CTX.kernel_build_chain_atomic([name])
    try:
        made = await chain.run_async(_typed(chunk, content_type), {name: parameters})
    except Exception as error:
        return None, error
    return (list(made) if isinstance(made, (list, tuple)) else [made]), None


async def _unpack(chunk, server_type, layers):
    """Сжатое при передаче → `(чанк, плашки)`: по слою на способ из `content_encoding`, эффектором распаковки по типу
    байт; распакованное получает тип сервера и его сведения. Распаковать нечем или не вышло — чанк как есть с плашкой."""
    ctx = state.CTX
    for layer in reversed(layers):
        content_type, _ = await content_type_of(chunk)
        name = extractor_name(content_type) if content_type else None
        effector = ctx.kernel_get_effector_atomic(name) if name else None
        if effector is None:
            return chunk, (texts.text('cannot_unpack', encoding=layer, name=chunk.visible_name),)
        made, error = await _run(name, chunk, content_type, {})
        if error is not None or len(made) != 1 or isinstance(made[0], TextChunk):
            reason = _failure(content_type, error) if error is not None else \
                texts.text('cannot_unpack', encoding=layer, name=chunk.visible_name)
            return chunk, (reason,)
        chunk = made[0]
    media = _media_type(server_type)
    if media is not None:
        chunk = _typed(chunk, media)
    if server_type:
        chunk.meta.set(AREA_GLOBAL, CONTENT_TYPE_KEY, server_type)
    return chunk, ()


def _redirects(made):
    """Адреса переадресации, которые извлекатель модуля положил на чанки результата (мета `redirect_url`), по порядку,
    без повторов."""
    found = []
    for item in made:
        has, url = item.meta.find_visible(REDIRECT_KEY)
        if has and isinstance(url, str) and url and url not in found:
            found.append(url)
    return found


def _empty(made):
    return not made or all(isinstance(item, TextChunk) and not item.text.strip() for item in made)


async def extract(chunk, multimodal, cap, base_url='', *, source_sections=False, identified=None):
    """Один добытый чанк → `(чанки, плашки)`: единицы извлекателя или сам чанк с плашкой; нераспознанные байты,
    похожие на текст, — текстом (не больше `cap` байт: дальше всё равно срежут лимиты ответа)."""
    ctx = state.CTX
    server_type, layers = _server_facts(chunk)
    planks = ()
    if layers and not isinstance(chunk, TextChunk):
        chunk, planks = await _unpack(chunk, server_type, layers)
        if planks:
            return (chunk,), planks
    content_type, recognized = identified or await content_type_of(chunk)
    if isinstance(chunk, TextChunk) and (content_type is None or content_type == PLAIN):
        return (chunk,), ()
    name = extractor_name(content_type) if content_type else None
    effector = ctx.kernel_get_effector_atomic(name) if name else None
    if effector is None and not recognized and not isinstance(chunk, TextChunk) and \
            (content_type is None or content_type.startswith(TEXT_FAMILY)
             or source_sections and content_type == 'application/octet-stream'):
        text = await _as_text(chunk, cap, _charset(server_type))
        if text is not None:
            cut = (texts.text('cut', limit='max_bytes_total'),) if source_sections and chunk.size > cap else ()
            return (text,), cut
    if content_type is None:
        ctx.kernel_notify_atomic(SEVERITY_INFO, NO_EXTRACTOR, {'type': None})
        return (chunk,), (texts.text('unknown_type', name=chunk.visible_name),)
    if effector is None and recognized:
        return (chunk,), ()
    if effector is None:
        ctx.kernel_notify_atomic(SEVERITY_INFO, NO_EXTRACTOR, {'type': content_type})
        return (chunk,), (texts.text('no_extractor', type=content_type),)
    made, error = await _run(name, chunk, content_type,
                             _parameters(effector, multimodal, base_url, server_type, source_sections))
    if error is not None:
        return (chunk,), (_failure(content_type, error),)
    redirects = _redirects(made)
    planks = tuple(texts.text('redirect', url=url) for url in redirects)
    if source_sections:
        return tuple(made), planks
    if _empty(made) and (chunk.size if not isinstance(chunk, TextChunk) else len(chunk.text.strip())):
        return (), planks or (texts.text('no_text', type=content_type),)
    return tuple(item for item in made if not (isinstance(item, TextChunk) and not item.text.strip())), planks
