# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждения о трёхмерных сценах для движка правил (арх §11). Заход 1 — распознавание: `scene.is_content`.

Аргумент — чанк (или набор чанков: тогда верно для каждого). Проверяются байты, а не подсказка типа: подсказка бывает
пустой, лживой и добросовестно неверной. Читается только шапка (первые килобайты всегда в памяти) — тем же разбором,
что у анализатора распознавания (`measure.recognize`, одна реализация). Три формата по шапке решаются не всегда (арх
§6: glTF JSON, текстовый `.m3d`, 3MF) — тогда у утверждения третий исход: ошибка проверки с объяснением, не «ложь»
(как у картинок, чей заголовок не влез в шапку). Причины провала — словами на языке проверки."""
from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.multimodal import SyncAttemptRefusedError
from kernel.rules import AssertionParameter
from kernel.rules.kit import fail
from modules.graphics3d import formats, measure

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


def assertions():
    """Описания регистраций (порядок канона: распознавание → свойства)."""
    return [dict(name='scene.is_content', body=is_content, schema=(P('format', 'str_list', ()),), sync_allowed=True,
                 description='чанк хранит трёхмерную сцену (по сигнатуре): m3d, glb, gltf, obj, stl, ply, 3mf, 3ds, '
                             'dxf; `format` — только эти расширения',
                 prose={'ru': _prose_is_content('ru'), 'en': _prose_is_content('en')})]
