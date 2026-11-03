# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Извлечение (арх §5–§6, справблок §3; ТЗ §3.4): добытые байты → эффектор разбора контейнера `043` → единицы-чанки.

Тип — по байтам дверью распознавания ядра (`kernel_detect_content_type_or_ambiguity_async`; подсказка — только если
байты не распознаны: подсказка не тип); у текстового чанка — его подсказка (распознаватели типов — по байтам). Имя
извлекателя — по конвенции, без сканов реестра: `converter_<kernel_normalize_type_hint_atomic(тип)>_extract`; есть —
цепочка из одного звена (`kernel_build_chain_atomic`), вход — чанк с подсказкой своего типа (эффекторы принимают вход
по подсказке: копия на том же блоке, байты не копируются); нет — чанк как есть, плашка и INFO
`universal_access.no_extractor`. Текст без подсказки и `text/plain` — единица: как есть, без плашки.

Единица или неподдержанный контейнер (концепт: «единицы не трогаются»; «формат без эффектора — как есть + плашка»)
различаются без знания форматов: бинарный чанк, чей тип распознан по байтам (какой-то модуль контента его знает), а
извлекателя у типа нет, — единица (картинка, звук): как есть, без плашки; тип не распознан никем — «формат не
поддержан установленными модулями»: плашка и оповещение. У текста распознавания по байтам нет — судит подсказка: не
простой текст и извлекателя нет (HTML до поставки своего извлекателя) — плашка и оповещение.

Параметры извлекателю — конвенция владельца 03.11 (ТЗ §3.6): `with_images` (bool) и `max_images` (int); передаются
только те, что объявлены в паспорте эффектора (лишний ключ параметров — ошибка исполнения, а извлекатель модуля видео
их пока не объявляет — отчёт захода)."""
import codecs

from kernel.entities.chunks import TextChunk
from kernel.notifications import SEVERITY_INFO
from modules.universal_access import state, texts

NO_EXTRACTOR = 'universal_access.no_extractor'
PLAIN = 'text/plain'
WITH_IMAGES = 'with_images'
MAX_IMAGES = 'max_images'
#: Адрес источника — извлекателю веб-страниц для абсолютных ссылок (объявлен — получит; HTML-извлекатель модуля).
BASE_URL = 'base_url'
TEXT_FAMILY = 'text/'
#: Образец для определителя кодировки ядра — до 2 КБ (`kernel_detect_text_encoding_non_atomic`).
SAMPLE_BYTES = 2048
ZERO = 0


def extractor_name(content_type):
    return f'converter_{state.CTX.kernel_normalize_type_hint_atomic(content_type)}_extract'


async def content_type_of(chunk):
    """`(тип, распознан ли по байтам)`: текстовый — подсказка (`None` — простой текст); бинарный — по байтам, не
    распознан — подсказка."""
    hint = (chunk.type_hint or '').strip().casefold() or None
    if isinstance(chunk, TextChunk):
        return hint, False
    detection = await state.CTX.kernel_detect_content_type_or_ambiguity_async(chunk, chunk.extension)
    return detection.content_type or hint, detection.content_type is not None


def _parameters(effector, multimodal, base_url):
    wanted = {WITH_IMAGES: bool(multimodal), MAX_IMAGES: int(state.SETTINGS.multimodal.max_images),
              BASE_URL: base_url}
    declared = effector.parameters.names
    return {name: value for name, value in wanted.items() if name in declared}


def _typed(chunk, content_type):
    if (chunk.type_hint or '').casefold() == content_type:
        return chunk
    return state.CTX.kernel_copy_chunk_atomic(chunk, type_hint=content_type)


async def _as_text(chunk, cap):
    """Нераспознанные байты, похожие на текст, → текстовый чанк (первые `cap` байт); не текст — `None`. Признак
    двоичного — нулевой байт в образце (в тексте однобайтовых кодировок и UTF-8 его не бывает; UTF-16/32 с BOM
    распознаёт определитель ядра); кодировка — определителем ядра по образцу."""
    ctx = state.CTX
    sample = bytes(await chunk.read_async(0, min(chunk.size, SAMPLE_BYTES)))
    found = ctx.kernel_detect_text_encoding_non_atomic(sample)
    codec = found[0] if found else None
    if codec is None or (ZERO in sample and found[1] < 1.0):
        return None
    data = bytes(await chunk.read_async(0, min(chunk.size, cap)))
    return TextChunk(codecs.decode(data, codec, errors='replace'))


async def extract(chunk, multimodal, cap, base_url=''):
    """Один добытый чанк → `(чанки, плашки)`: единицы извлекателя или сам чанк с плашкой; нераспознанные байты,
    похожие на текст, — текстом (не больше `cap` байт: дальше всё равно срежут лимиты ответа)."""
    ctx = state.CTX
    content_type, recognized = await content_type_of(chunk)
    if content_type is None and isinstance(chunk, TextChunk) or content_type == PLAIN:
        return (chunk,), ()
    if not recognized and not isinstance(chunk, TextChunk) and (content_type is None
                                                                or content_type.startswith(TEXT_FAMILY)):
        text = await _as_text(chunk, cap)
        if text is not None:
            return (text,), ()
    if content_type is None:
        ctx.kernel_notify_atomic(SEVERITY_INFO, NO_EXTRACTOR, {'type': None})
        return (chunk,), (texts.text('unknown_type', name=chunk.visible_name),)
    name = extractor_name(content_type)
    effector = ctx.kernel_get_effector_atomic(name)
    if effector is None and recognized:
        return (chunk,), ()
    if effector is None:
        ctx.kernel_notify_atomic(SEVERITY_INFO, NO_EXTRACTOR, {'type': content_type})
        return (chunk,), (texts.text('no_extractor', type=content_type),)
    chain = ctx.kernel_build_chain_atomic([name])
    try:
        made = await chain.run_async(_typed(chunk, content_type), {name: _parameters(effector, multimodal, base_url)})
    # Сбой извлекателя (битый или обрезанный файл, поломка эффектора) ядро уже доложило на своей границе
    # (`effector_error` с модулем-владельцем); исключение приходит вызывающему с сохранённым типом тела — какого
    # класса, знает только эффектор. Пачка из-за одного источника не падает (справблок §4): источник уходит как есть
    # с плашкой и причиной. Отмена (`CancelledError`) сюда не попадает — она не `Exception`.
    except Exception as error:
        return (chunk,), (texts.text('extract_failed', type=content_type, error=str(error).splitlines()[0][:300]
                                     if str(error) else type(error).__name__),)
    if isinstance(made, (list, tuple)):
        return tuple(made), ()
    return (made,), ()
