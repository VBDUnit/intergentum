# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Бекенд просмотрщика сцены в окне интерфейса (арх §6.4, §8; навык modules/viewers.md §4) — публичная функция
`render_scene_view(chunk_id, op, args, api)`, её зовёт модуль gui обязательной процедурой.

Операции:
- `glb` → `('model/gltf-binary', байты)` — снимок сцены для страницы просмотрщика (`converter_model_view` в пуле);
- `png` → `('image/png', байты)` — запасная картинка без WebGL2 (`converter_model_view_image`; `args`: `width`,
  `height`, `mode`).

Чанк — `api.chunk` как есть (тело в память не копируется); тип — по байтам: подсказка бывает пустой или лживой,
эффекторам нужна копия с подсказкой своего формата. Ожидаемые отказы (не сцена, негодный вход, неизвестная
операция) — ответом-структурой с кодом (`{'error': …}`), не исключением: исключение бекенда gui докладывает поломкой.
Ответ зависит только от чанка и аргументов — gui кеширует его."""
from kernel.multimodal import EffectorInputError
from modules.graphics3d import formats, measure, state

STRUCT = 'struct'
GLB_HINT = 'model/gltf-binary'
PNG_HINT = 'image/png'


def _typed(chunk, fmt):
    if (chunk.type_hint or '').casefold() == fmt.hint:
        return chunk
    return state.CTX.kernel_copy_chunk_atomic(chunk, type_hint=fmt.hint)


def _int(args, key):
    value = args.get(key)
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


async def render_scene_view(chunk_id, op, args, api=None):
    if op == 'preview_info':
        # Точный размер GLB станет известен только после ограниченной подготовки в пуле.
        return STRUCT, {'version': 1, 'mode': 'finite', 'content_type': GLB_HINT,
                        'bytes': None, 'decoded_bytes': None, 'resources': []}
    if op not in ('glb', 'png'):
        return STRUCT, {'error': 'unknown_op'}
    if api is None:
        return STRUCT, {'error': 'no_chunk'}
    chunk = api.chunk
    memory = getattr(api, 'preview_memory', None)
    if memory is not None and chunk.size > memory:
        return STRUCT, {'error': 'preview_memory'}
    fmt = await measure.recognize_async(chunk)
    if fmt is None or fmt is formats.UNDECIDED or fmt.hint not in formats.VIEWER_HINTS:
        return STRUCT, {'error': 'not_scene'}
    chunk = _typed(chunk, fmt)
    args = dict(args or {})
    try:
        if op == 'glb':
            limits = {} if memory is None else {'memory_bytes': memory}
            made = await state.CTX.kernel_get_effector_atomic('converter_model_view').invoke_async(chunk, limits)
            if getattr(api, 'preview_limit', None) is not None and made.size > api.preview_limit:
                return STRUCT, {'error': 'preview_too_large', 'representation_bytes': made.size}
            return GLB_HINT, bytes(await made.read_all_async())
        parameters = {key: value for key, value in (('width', _int(args, 'width')), ('height', _int(args, 'height')))
                      if value is not None}
        if isinstance(args.get('mode'), str):
            parameters['mode'] = args['mode']
        saved = args.get('state')
        if parameters.get('mode') == 'markup' and isinstance(saved, dict) and isinstance(saved.get('level'), str):
            parameters['markup_level'] = saved['level']
        made = await state.CTX.kernel_get_effector_atomic('converter_model_view_image').invoke_async(chunk, parameters)
        return PNG_HINT, bytes(await made.read_all_async())
    except EffectorInputError as error:
        return STRUCT, {'error': 'bad_input', 'text': error.text}


#: (имя, функция, описание, класс) — регистрирует `main.py`.
def registrations():
    from kernel.modules import FUNCTION_ASYNC
    return (('render_scene_view', render_scene_view,
             'бекенд просмотрщика сцены в окне интерфейса: glb — снимок для страницы, png — картинка без WebGL2',
             FUNCTION_ASYNC),)
