# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждения об изображениях для движка правил (арх §11): распознавание по сигнатуре, свойства по шапке, число
кадров (проход по файлу), комбинатор «для показателя верно вложенное»; над строкой аргумента тула — `image.is_color`
(цвет в форме тел тулов: тот же разбор `parse.color` / `parse.paint`).

Аргумент — чанк (или набор чанков: тогда верно для каждого). Проверяются байты, а не подсказка типа: подсказка бывает
пустой, лживой и добросовестно неверной. Синхронные читают только шапку (первые килобайты всегда в памяти) —
показатели берёт `measure`, те же функции, что у анализаторов модуля (одна реализация). Шапка, чей заголовок не влез в
первые килобайты (длинный EXIF перед размерами jpeg), — у синхронных третий исход: ошибка проверки с объяснением, не
«ложь»; комбинатор `image.measure` в таком случае дочитывает тело асинхронно.
Причины провала — словами на языке проверки."""
from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.rules import AssertionParameter
from kernel.rules.kit import NOT_READY, fail, fetch
from kernel.multimodal import SyncAttemptRefusedError
from modules.images import formats, limits, measure, parse
from modules.images.lib import microimg

P = AssertionParameter
#: Границы диапазонов по умолчанию: «от нуля» и «без верхней границы» в пределах целого 32 бит.
LOW, HIGH = 0, 2 ** 31 - 1
MEASURES = ('width', 'height', 'area', 'colorspace', 'frame_count')
SYNC_MEASURES = ('width', 'height', 'area', 'colorspace')


def _shown(value):
    return ', '.join(str(item) for item in value) if isinstance(value, (list, tuple, set)) else value


def _prose(ru, en):
    """Прозы — ручные фразы о проверяемом изображении (их читает модель в правах ролей); списки — через запятую."""
    return {'ru': lambda params: ru.format_map({key: _shown(value) for key, value in params.items()}),
            'en': lambda params: en.format_map({key: _shown(value) for key, value in params.items()})}


def _chunks(argument):
    if isinstance(argument, (BinaryChunk, TextChunk)) or hasattr(argument, 'try_read'):
        return (argument,)
    if isinstance(argument, (list, tuple)) and argument and all(hasattr(item, 'try_read') for item in argument):
        return tuple(argument)
    return None


def _per_chunk(argument, ctx, test):
    chunks = _chunks(argument)
    if chunks is None:
        return fail(ctx, f'аргумент не чанк: {type(argument).__name__}', f'the argument is not a chunk: '
                                                                          f'{type(argument).__name__}')
    for chunk in chunks:
        verdict = test(chunk)
        if verdict is not True:
            return verdict
    return True


def _recognized(chunk):
    if isinstance(chunk, TextChunk):
        return None
    if chunk.type_hint in formats.PIPELINE_HINTS:
        return 'raw'
    return formats.recognize(measure.head_of(chunk))


def _measures(chunk):
    try:
        return measure.of_chunk(chunk)
    except SyncAttemptRefusedError as error:
        raise ValueError(f'{chunk.diagnostic_name}: the image header does not fit the first kilobytes; check it '
                         f'asynchronously ({error})') from error


# --- распознавание ---

def is_content(argument, ctx=None):
    def test(chunk):
        if _recognized(chunk) is not None:
            return True
        return fail(ctx, f'{chunk.visible_name} — не изображение', f'{chunk.visible_name} is not an image')
    return _per_chunk(argument, ctx, test)


def _is_format(name):
    title = formats.BY_NAME[name].title

    def body(argument, ctx=None):
        def test(chunk):
            fmt = _recognized(chunk)
            if fmt not in (None, 'raw') and fmt.name == name:
                return True
            found = 'не изображение' if fmt is None else ('несжатые пиксели' if fmt == 'raw' else fmt.title)
            found_en = 'not an image' if fmt is None else ('raw pixels' if fmt == 'raw' else fmt.title)
            return fail(ctx, f'{chunk.visible_name} — не {title}, а {found}',
                        f'{chunk.visible_name} is not {title} but {found_en}')
        return _per_chunk(argument, ctx, test)
    body.__name__ = f'is_{name}'
    return body


def _is_kind(kind, ru, en):
    def body(argument, ctx=None):
        def test(chunk):
            fmt = _recognized(chunk)
            ok = {'raw': fmt == 'raw', 'vector': fmt not in (None, 'raw') and fmt.vector,
                  'raster': fmt == 'raw' or fmt is not None and not fmt.vector}[kind]
            return True if ok else fail(ctx, f'{chunk.visible_name} — {ru}', f'{chunk.visible_name} {en}')
        return _per_chunk(argument, ctx, test)
    body.__name__ = f'is_{kind}'
    return body


# --- свойства по шапке ---

def _range_body(what, ru, en):
    def body(argument, min=LOW, max=HIGH, ctx=None):
        def test(chunk):
            m = _measures(chunk)
            value = {'width': m.width_px, 'height': m.height_px, 'long_side': max_(m.width_px, m.height_px),
                     'short_side': min_(m.width_px, m.height_px)}[what]
            if min <= value <= max:
                return True
            return fail(ctx, f'{ru} {chunk.visible_name} — {value} пикселей, нужно от {min} до {max}',
                        f'{en} of {chunk.visible_name} is {value} px, expected {min}..{max}')
        return _per_chunk(argument, ctx, test)
    body.__name__ = f'{what}_in_range'
    return body


max_, min_ = max, min


def _multiple_body(what):
    def body(argument, divisor, ctx=None):
        if divisor <= 0:
            raise ValueError(f'divisor must be positive, got {divisor}')

        def test(chunk):
            m = _measures(chunk)
            sides = {'width': (m.width_px,), 'height': (m.height_px,), 'size': (m.width_px, m.height_px)}[what]
            if all(side % divisor == 0 for side in sides):
                return True
            shown = 'x'.join(str(side) for side in sides)
            return fail(ctx, f'{chunk.visible_name}: {shown} не кратно {divisor}',
                        f'{chunk.visible_name}: {shown} is not a multiple of {divisor}')
        return _per_chunk(argument, ctx, test)
    body.__name__ = f'{what}_multiple_of'
    return body


def colorspace_in(argument, set, ctx=None):
    allowed = {item.casefold() for item in set}

    def test(chunk):
        mode = _measures(chunk).color_mode
        if mode in allowed:
            return True
        return fail(ctx, f'цветовое пространство {chunk.visible_name} — {mode}, нужно одно из {sorted(allowed)}',
                    f'colour space of {chunk.visible_name} is {mode}, expected one of {sorted(allowed)}')
    return _per_chunk(argument, ctx, test)


def has_alpha(argument, ctx=None):
    def test(chunk):
        if _measures(chunk).has_alpha:
            return True
        return fail(ctx, f'у {chunk.visible_name} нет прозрачности', f'{chunk.visible_name} has no alpha channel')
    return _per_chunk(argument, ctx, test)


# --- число кадров: проход по файлу, асинхронный вид ---

def _never(argument, **params):
    return False


def _unreachable(argument, ctx=None, **params):
    raise RuntimeError('frame_count_in_range runs asynchronously only: the count needs a pass over the whole file')


async def frame_count_in_range_async(argument, min=LOW, max=HIGH, ctx=None):
    chunks = _chunks(argument)
    if chunks is None:
        return fail(ctx, f'аргумент не чанк: {type(argument).__name__}',
                    f'the argument is not a chunk: {type(argument).__name__}')
    for chunk in chunks:
        count = (await measure.of_chunk_async(chunk, full=True)).frame_count
        if not min <= count <= max:
            return fail(ctx, f'в {chunk.visible_name} {count} кадров, нужно от {min} до {max}',
                        f'{chunk.visible_name} has {count} frames, expected {min}..{max}')
    return True


# --- пределы модели (над словарём политики инференса) ---

LIMIT_KEYS = ('max_side', 'max_pixels', 'max_bytes')


def model_limits(policy):
    """Пределы картинки текущей модели: `model.limits.image` словаря политики, недостающее — `[limits_image]` модуля
    (арх §6, §13: ключи раздела — наши, инференс передаёт их конвертом)."""
    from modules.images import state
    defaults = state.SETTINGS.limits_image
    model = policy.get('model') if isinstance(policy.get('model'), dict) else {}
    limits = model.get('limits') if isinstance(model.get('limits'), dict) else {}
    given = limits.get('image') if isinstance(limits.get('image'), dict) else {}
    return {key: int(given[key]) if isinstance(given.get(key), (int, float)) and not isinstance(given.get(key), bool)
            else getattr(defaults, key) for key in LIMIT_KEYS}


def within_model_limits(argument, ctx=None):
    """Картинка в пределах модели (арх §11, решение владельца 30.10): большая сторона, площадь и байты — у сырья вес
    сырья (ширина × высота × байт на пиксель), у закодированной — размер файла; предел 0 — без предела. Формат не
    проверяет — это дело стокового финала инференса."""
    if not isinstance(argument, dict) or argument.get('chunk') is None:
        return fail(ctx, 'нужен словарь политики с чанком', 'a policy dictionary with a chunk is required')
    chunk = argument['chunk']
    if _chunks(chunk) is None:
        return fail(ctx, f'аргумент не чанк: {type(chunk).__name__}', f'the argument is not a chunk: '
                                                                      f'{type(chunk).__name__}')
    limits = model_limits(argument)
    m = _measures(chunk)
    weight = (m.width_px * m.height_px * microimg.bytes_per_pixel(m.format)
              if chunk.type_hint in formats.PIPELINE_HINTS
              else chunk.size)
    for key, value, ru, en in (('max_side', max_(m.width_px, m.height_px), 'большая сторона', 'the long side'),
                               ('max_pixels', m.area_px, 'площадь', 'the area'),
                               ('max_bytes', weight, 'вес', 'the weight')):
        if limits[key] > 0 and value > limits[key]:
            return fail(ctx, f'{chunk.visible_name}: {ru} {value} больше предела модели {limits[key]}',
                        f'{chunk.visible_name}: {en} {value} is over the model limit {limits[key]}')
    return True


# --- цвет аргумента тула (над строкой, не над чанком) ---

def is_color(argument, allow_alpha=True, allow_gradient=False, ctx=None):
    """Строка — цвет ровно в той форме, которую принимают тела тулов (решение владельца 03.11): разбор — тот же
    `parse.color` / `parse.paint`, что у тел, в строгом виде (то, что тело молча зажимает, — отказ). Края, которых разбор
    не видит: длина (`limits.COLOR_TEXT` / `PAINT_TEXT` — до разбора, чтобы проверка была дешёвой при любом входе),
    только печатные ASCII (управляющие и юникодные двойники вроде знака Кельвина, который `lower()` превращает в `k`),
    без пробелов по краям (тело их срезает, право — нет: одна форма записи)."""
    if not isinstance(argument, str):
        return fail(ctx, f'цвет — не строка, а {type(argument).__name__}',
                    f'the colour is not a string but {type(argument).__name__}')
    most = limits.PAINT_TEXT if allow_gradient else limits.COLOR_TEXT
    if not 1 <= len(argument) <= most:
        return fail(ctx, f'длина цвета — {len(argument)} знаков, допустимо от 1 до {most}',
                    f'the colour is {len(argument)} characters long, expected 1..{most}')
    if not all(' ' <= char <= '~' for char in argument):
        return fail(ctx, f'в цвете {argument!r} есть управляющие или не-ASCII символы',
                    f'the colour {argument!r} has control or non-ASCII characters')
    if argument != argument.strip():
        return fail(ctx, f'у цвета {argument!r} пробелы по краям', f'the colour {argument!r} has spaces around it')
    try:
        if allow_gradient:
            parse.paint(argument, strict=True, alpha=allow_alpha)
        else:
            parse.color(argument, strict=True, alpha=allow_alpha)
    except ValueError as error:
        return fail(ctx, f'{argument!r} — не цвет: {error}', f'{argument!r} is not a colour: {error}')
    return True


def _color_prose(language):
    def prose(params):
        alpha, gradient = params.get('allow_alpha', True), params.get('allow_gradient', False)
        if language == 'ru':
            text = ('цвет: имя (red), #RGB, #RRGGBB, #RRGGBBAA, rgb(r, g, b), rgba(r, g, b, a) или transparent'
                    if alpha else 'цвет без прозрачности: имя (red), #RGB, #RRGGBB или rgb(r, g, b)')
            return text + (f', либо градиент linear|radial|conic|corner:цвет,цвет,… из 2–{limits.GRADIENT_COLORS} '
                           f'имён или #hex' if gradient else '')
        text = ('a colour: a name (red), #RGB, #RRGGBB, #RRGGBBAA, rgb(r, g, b), rgba(r, g, b, a) or transparent'
                if alpha else 'a colour without transparency: a name (red), #RGB, #RRGGBB or rgb(r, g, b)')
        return text + (f', or a gradient linear|radial|conic|corner:colour,colour,… of 2–{limits.GRADIENT_COLORS} '
                       f'names or #hex' if gradient else '')
    return prose


# --- комбинатор ---

def _measure_value(m, what):
    return {'width': m.width_px, 'height': m.height_px, 'area': m.area_px, 'colorspace': m.color_mode,
            'frame_count': m.frame_count}[what]


def measure_body(argument, measure_name, inner, ctx=None):
    """Для показателя картинки верно вложенное утверждение (тело-генератор: значение — вложенному)."""
    if measure_name not in MEASURES:
        raise ValueError(f'measure is one of {", ".join(MEASURES)}, got {measure_name!r}')
    chunks = _chunks(argument)
    if chunks is None:
        result = fail(ctx, f'аргумент не чанк: {type(argument).__name__}',
                      f'the argument is not a chunk: {type(argument).__name__}')
        return result
    for chunk in chunks:
        if measure_name in SYNC_MEASURES:
            # Шапка, чей заголовок не влез в первые килобайты (длинный EXIF перед размерами jpeg), — не ошибка
            # проверки, а асинхронное дочитывание: так права проверяют стороны любой картинки.
            value = yield fetch(lambda chunk=chunk: _header_now(chunk, measure_name),
                                lambda chunk=chunk: _header_later(chunk, measure_name), 'image header')
        else:
            value = yield fetch(lambda: NOT_READY, lambda chunk=chunk: _frames(chunk), 'frame count')
        result = yield inner(value)
        if result is not True:
            return result
    return True


def _header_now(chunk, what):
    try:
        return _measure_value(measure.of_chunk(chunk), what)
    except SyncAttemptRefusedError:
        return NOT_READY


async def _header_later(chunk, what):
    return _measure_value(await measure.of_chunk_async(chunk), what)


async def _frames(chunk):
    return (await measure.of_chunk_async(chunk, full=True)).frame_count


def _sync(name, body, schema, ru, en, description):
    return dict(name=name, body=body, schema=schema, sync_allowed=True, description=description, prose=_prose(ru, en))


RANGE = (P('min', 'int', LOW), P('max', 'int', HIGH))


def assertions():
    """Описания регистраций (порядок канона: распознавание → свойства → глубже шапки → комбинатор)."""
    made = [_sync('image.is_content', is_content, (), 'это изображение', 'is an image',
                  'чанк хранит изображение любого поддержанного вида (по сигнатуре; сырьё — по подсказке и мете)')]
    for fmt in formats.ENCODED:
        made.append(_sync(f'image.is_{fmt.name}', _is_format(fmt.name), (), f'это изображение {fmt.title}',
                          f'is a {fmt.title} image', f'чанк хранит изображение {fmt.title} (по сигнатуре)'))
    made += [
        _sync('image.is_raw', _is_kind('raw', 'не несжатые пиксели', 'does not hold raw pixels'), (),
              'это несжатые пиксели', 'holds raw pixels', 'чанк хранит несжатые пиксели конвейера'),
        _sync('image.is_vector', _is_kind('vector', 'не векторное изображение', 'is not a vector image'), (),
              'это векторное изображение', 'is a vector image', 'векторное изображение (svg, emf, wmf)'),
        _sync('image.is_raster', _is_kind('raster', 'не растровое изображение', 'is not a raster image'), (),
              'это растровое изображение', 'is a raster image', 'растровое изображение'),
    ]
    for what, ru, en, ru_prose, en_prose in (
            ('width', 'ширина', 'width', 'ширина изображения — от {min} до {max} пикселей', 'image width is {min}–{max} px'),
            ('height', 'высота', 'height', 'высота изображения — от {min} до {max} пикселей', 'image height is {min}–{max} px'),
            ('long_side', 'большая сторона', 'long side', 'большая сторона изображения — от {min} до {max} пикселей',
             'the long side of the image is {min}–{max} px'),
            ('short_side', 'меньшая сторона', 'short side', 'меньшая сторона изображения — от {min} до {max} пикселей',
             'the short side of the image is {min}–{max} px')):
        made.append(_sync(f'image.{what}_in_range', _range_body(what, ru, en), RANGE,
                          ru_prose, en_prose,
                          f'{ru} картинки в диапазоне'))
    made += [
        _sync('image.width_multiple_of', _multiple_body('width'), (P('divisor', 'int'),),
              'ширина изображения кратна {divisor}', 'image width is a multiple of {divisor}', 'ширина кратна делителю'),
        _sync('image.height_multiple_of', _multiple_body('height'), (P('divisor', 'int'),),
              'высота изображения кратна {divisor}', 'image height is a multiple of {divisor}', 'высота кратна делителю'),
        _sync('image.size_multiple_of', _multiple_body('size'), (P('divisor', 'int'),),
              'обе стороны изображения кратны {divisor}', 'both image sides are multiples of {divisor}',
              'обе стороны кратны делителю'),
        _sync('image.colorspace_in', colorspace_in, (P('set', 'str_list'),),
              'цветовое пространство изображения — одно из: {set}', 'image colour space is one of: {set}',
              'цветовое пространство из набора (rgb, rgba, gray, graya, cmyk)'),
        _sync('image.has_alpha', has_alpha, (), 'у изображения есть прозрачность', 'the image has an alpha channel',
              'есть альфа-канал'),
        _sync('image.within_model_limits', within_model_limits, (), 'картинка в пределах модели',
              'the image is within the model limits',
              'над словарём политики инференса: сторона, площадь и байты (у сырья — вес сырья) не больше '
              'model.limits.image (пусто — умолчания [limits_image])'),
        dict(name='image.is_color', body=is_color, sync_allowed=True,
             schema=(P('allow_alpha', 'bool', True), P('allow_gradient', 'bool', False)),
             description='над строкой аргумента тула: цвет в форме, которую принимают тела тулов (тот же разбор '
                         'parse.color / parse.paint); allow_alpha — формы с прозрачностью, allow_gradient — градиент',
             prose={'ru': _color_prose('ru'), 'en': _color_prose('en')}),
        dict(name='image.frame_count_in_range', body=_unreachable, schema=RANGE, sync_allowed=False,
             description='число кадров в диапазоне (проход по файлу)', can_run_sync=_never,
             body_async=frame_count_in_range_async,
             prose=_prose('в изображении от {min} до {max} кадров', 'the image has {min}–{max} frames')),
        dict(name='image.measure', body=measure_body, sync_allowed=False, awaits=True,
             schema=(P('measure_name', 'choice', choices=MEASURES), P('inner', 'assertion')),
             description='для показателя картинки верно вложенное утверждение',
             prose=_prose('для показателя {measure_name} изображения верно: {inner}',
                         'for the image {measure_name}: {inner}')),
    ]
    return made
