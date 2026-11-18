# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тексты модуля для агента на двух языках (навык tools §9а: тул сам ничего не переводит — словарь и язык системы).
Язык — глобальная переменная `kernel_language`; нет текста на языке — английский. Механизм защиты библиотеки в текстах
не упоминается (арх §13): «слишком тяжело» — без слов о том, почему."""
from modules.images import state

LANGUAGE_VARIABLE = 'kernel_language'
DEFAULT_LANGUAGE = 'en'

TEXTS = {
    'not_image': {'ru': '{name} — не изображение (по содержимому формат не распознан).',
                  'en': '{name} is not an image (no known format in its content).'},
    'one_image': {'ru': 'нужно ровно одно изображение в аргументе {argument}, получено {count}.',
                  'en': 'exactly one image is expected in {argument}, got {count}.'},
    'batch_count': {'ru': 'аргумент image принимает от 1 до {limit} изображений, получено {count}.',
                    'en': 'image takes 1 to {limit} attachments, got {count}.'},
    'batch_size': {'ru': 'общий размер изображений превышает {limit} байт. Разбейте список на несколько вызовов.',
                   'en': 'the images exceed {limit} bytes in total. Split the list into smaller calls.'},
    'vector_first': {'ru': '{name} — векторное изображение ({format}): сначала растеризуйте его тулом '
                           'image_render_vector, потом обрабатывайте.',
                     'en': '{name} is a vector image ({format}): rasterize it with image_render_vector first.'},
    'not_vector': {'ru': '{name} — не векторное изображение: image_render_vector принимает svg, emf и wmf.',
                   'en': '{name} is not a vector image: image_render_vector takes svg, emf and wmf.'},
    'vector_source': {'ru': 'нужен ровно один источник: вектор-вложение в image или текст svg в svg (получено: {got}).',
                      'en': 'give exactly one source: a vector attachment in image or svg text in svg (got: {got}).'},
    'not_svg_text': {'ru': 'текст в svg — не svg: нужен корневой элемент <svg …>…</svg>.',
                     'en': 'the svg text is not svg: it needs a root element <svg …>…</svg>.'},
    'bad_argument': {'ru': 'неверный аргумент: {error}', 'en': 'invalid argument: {error}'},
    'broken': {'ru': '{name}: файл изображения повреждён или не поддерживается ({error}).',
               'en': '{name}: the image file is broken or not supported ({error}).'},
    'broken_any': {'ru': 'файл изображения повреждён или не поддерживается ({error}).',
                   'en': 'the image file is broken or not supported ({error}).'},
    'too_heavy': {'ru': 'задача слишком тяжёлая или необычная для обработки: уменьшите изображение, число кадров '
                        'или объём рисования и повторите.',
                  'en': 'the task is too heavy or unusual to process: reduce the image, the number of frames or '
                        'the amount of drawing and try again.'},
    'failed': {'ru': 'обработка не удалась: {error}', 'en': 'processing failed: {error}'},
    'one_of': {'ru': 'аргумент {argument}: одно из {choices}, получено {value!r}.',
               'en': 'argument {argument}: one of {choices}, got {value!r}.'},
    'over_limit': {'ru': '{name}: {what} — {value}, допустимо {limit}; уменьшите и повторите.',
                   'en': '{name}: {what} is {value}, {limit} is allowed; reduce it and try again.'},
    'mark_or_text': {'ru': 'нужен ровно один знак: картинка в mark или текст в text.',
                     'en': 'give exactly one mark: an image in mark or text in text.'},
    'info': {'ru': 'формат: {format}; размер: {width}x{height}; режим: {mode}; прозрачность: {alpha}; кадров: {frames}'
                   '{dpi}{aspect}{details}',
             'en': 'format: {format}; size: {width}x{height}; mode: {mode}; alpha: {alpha}; frames: {frames}'
                   '{dpi}{aspect}{details}'},
    'yes': {'ru': 'есть', 'en': 'yes'},
    'no': {'ru': 'нет', 'en': 'no'},
    'dpi': {'ru': '; dpi: {x}x{y}', 'en': '; dpi: {x}x{y}'},
    'aspect': {'ru': '; соотношение пикселя: {value}', 'en': '; pixel aspect: {value}'},
    'details': {'ru': '; подробности: {value}', 'en': '; details: {value}'},
    'colors': {'ru': '{points}', 'en': '{points}'},
}


def language():
    found, value = state.CTX.kernel_global_try_get_atomic(LANGUAGE_VARIABLE)
    return value if found and value in ('ru', 'en') else DEFAULT_LANGUAGE


def text(key, **values):
    entry = TEXTS[key]
    return entry.get(language(), entry[DEFAULT_LANGUAGE]).format(**values)
