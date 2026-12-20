# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждения о трёхмерных сценах для движка правил (арх §11): распознавание `scene.is_content`; показатели
`scene.measure` (анализатор `analyzer_model_measure`) и проверка `scene.check_clean` (анализатор `analyzer_model_check`)
— асинхронные, считают в пуле те же анализаторы, что тулы (одна реализация).

Аргумент — чанк (или набор чанков: тогда верно для каждого). Проверяются байты, а не подсказка типа: подсказка бывает
пустой, лживой и добросовестно неверной. Читается только шапка (первые килобайты всегда в памяти) — тем же разбором,
что у анализатора распознавания (`measure.recognize`, одна реализация). Три формата по шапке решаются не всегда (арх
§6: glTF JSON, текстовый `.m3d`, 3MF) — тогда у утверждения третий исход: ошибка проверки с объяснением, не «ложь»
(как у картинок, чей заголовок не влез в шапку). Причины провала — словами на языке проверки."""
from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.multimodal import SyncAttemptRefusedError
from kernel.rules import AssertionParameter
from kernel.rules.kit import NOT_READY, fail, fetch
from modules.graphics3d import formats, measure, state
from modules.graphics3d.effectors.apply import MEASURES

P = AssertionParameter


def _shown(value):
    return ', '.join(str(item) for item in value) if isinstance(value, (list, tuple, set)) else value


def _chunks(argument):
    if isinstance(argument, (BinaryChunk, TextChunk)) or hasattr(argument, 'try_read'):
        return (argument,)
    if isinstance(argument, (list, tuple)) and argument and all(hasattr(item, 'try_read') for item in argument):
        return tuple(argument)
    return None


def _recognized(chunk):
    if isinstance(chunk, TextChunk):
        return None
    try:
        found = measure.recognize(chunk)
    except SyncAttemptRefusedError as error:
        raise ValueError(f'{chunk.diagnostic_name}: the header is not in memory ({error})') from error
    if found is formats.UNDECIDED:
        raise ValueError(f'{chunk.diagnostic_name}: the first kilobytes do not tell whether this is a 3D scene '
                         f'(glTF JSON, text .m3d and 3MF need more than the header)')
    return found


def is_content(argument, format=(), ctx=None):
    chunks = _chunks(argument)
    if chunks is None:
        return fail(ctx, f'аргумент не чанк: {type(argument).__name__}',
                    f'the argument is not a chunk: {type(argument).__name__}')
    wanted = {str(name).strip().lower().lstrip('.') for name in format}
    for chunk in chunks:
        fmt = _recognized(chunk)
        if fmt is None or fmt not in formats.MODELS:
            return fail(ctx, f'{chunk.visible_name} — не трёхмерная сцена', f'{chunk.visible_name} is not a 3D scene')
        if wanted and not wanted & set(fmt.extensions):
            return fail(ctx, f'{chunk.visible_name} — сцена {fmt.title}, а нужна: {_shown(sorted(wanted))}',
                        f'{chunk.visible_name} is a {fmt.title} scene, wanted: {_shown(sorted(wanted))}')
    return True


def _prose_is_content(language):
    def prose(params):
        names = _shown(params.get('format') or ())
        if language == 'ru':
            return f'это трёхмерная сцена формата: {names}' if names else 'это трёхмерная сцена'
        return f'is a 3D scene of format: {names}' if names else 'is a 3D scene'
    return prose


async def _analyzed(effector, chunk, parameters=None):
    return await state.CTX.kernel_get_effector_atomic(effector).invoke_async(chunk, parameters or {})


def measure_body(argument, name, inner, ctx=None):
    """Для показателя сцены верно вложенное утверждение (тело-генератор: значение — вложенному)."""
    if name not in MEASURES:
        raise ValueError(f'name is one of {", ".join(MEASURES)}, got {name!r}')
    chunks = _chunks(argument)
    if chunks is None:
        return fail(ctx, f'аргумент не чанк: {type(argument).__name__}',
                    f'the argument is not a chunk: {type(argument).__name__}')
    for chunk in chunks:
        found = yield fetch(lambda: NOT_READY, lambda chunk=chunk: _analyzed('analyzer_model_measure', chunk),
                            'scene measures')
        if name == 'volume' and not found['volume_available']:
            return fail(ctx, 'у сцены нет полного измерения объёма',
                        'total volume requires a valid closed solid for every body')
        result = yield inner(found[name])
        if result is not True:
            return result
    return True


def _never(argument, **params):
    return False


def _check_needs_the_pool(argument, ctx=None, **params):
    raise RuntimeError('scene.check_clean runs asynchronously only: the check reads the whole scene in the pool')


async def check_clean(argument, kinds=(), ctx=None):
    """Проверка сцены без находок (всех или только видов `kinds` — кодов правил проверки либы)."""
    chunks = _chunks(argument)
    if chunks is None:
        return fail(ctx, f'аргумент не чанк: {type(argument).__name__}',
                    f'the argument is not a chunk: {type(argument).__name__}')
    wanted = {str(kind).strip().upper() for kind in kinds}
    for chunk in chunks:
        found = await _analyzed('analyzer_model_check', chunk)
        hit = [kind for kind in found['kinds'] if not wanted or str(kind).upper() in wanted]
        if hit:
            return fail(ctx, f'{chunk.visible_name}: проверка нашла {_shown(hit)}',
                        f'{chunk.visible_name}: the check found {_shown(hit)}')
    return True


def _prose_measure(language):
    def prose(params):
        if language == 'ru':
            return f'для показателя {params.get("name")} сцены верно: {params.get("inner")}'
        return f'for the scene {params.get("name")}: {params.get("inner")}'
    return prose


def _prose_clean(language):
    def prose(params):
        kinds = _shown(params.get('kinds') or ())
        if language == 'ru':
            return f'проверка сцены без находок видов: {kinds}' if kinds else 'проверка сцены без находок'
        return f'the scene check finds nothing of kinds: {kinds}' if kinds else 'the scene check finds nothing'
    return prose


def assertions():
    """Описания регистраций (порядок канона: распознавание → свойства)."""
    return [dict(name='scene.is_content', body=is_content, schema=(P('format', 'str_list', ()),), sync_allowed=True,
                 description='чанк хранит трёхмерную сцену (по сигнатуре): m3d, glb, gltf, obj, stl, ply, 3mf, 3ds, '
                             'dxf, sat; `format` — только эти расширения',
                 prose={'ru': _prose_is_content('ru'), 'en': _prose_is_content('en')}),
            dict(name='scene.measure', body=measure_body, sync_allowed=False, awaits=True,
                 schema=(P('name', 'choice', choices=MEASURES), P('inner', 'assertion')),
                 description='для показателя сцены верно вложенное утверждение: ' + ', '.join(MEASURES),
                 prose={'ru': _prose_measure('ru'), 'en': _prose_measure('en')}),
            dict(name='scene.check_clean', body=_check_needs_the_pool, body_async=check_clean, sync_allowed=False,
                 can_run_sync=_never,
                 schema=(P('kinds', 'str_list', ()),),
                 description='проверка сцены без находок (`kinds` — только эти коды правил)',
                 prose={'ru': _prose_clean('ru'), 'en': _prose_clean('en')})]
