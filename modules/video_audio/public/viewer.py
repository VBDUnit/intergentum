# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Бекенд-часть просмотрщика звука и видео (арх §6 `.gui/viewers`, §8; договор gui — навык modules `viewers.md` §4).
Только рендер для показа, ничего не меняет.

Тело чанка кадр берёт сам общей операцией gui `gui.body`: браузер играет mp4/mov с H.264, webm с VP8/VP9 и обычный звук
(wav, mp3, aac, ogg, flac). Бекенд нужен для того, чего браузер не покажет:
- `op = "info"` — что это за медиа и играет ли его браузер: `{kind, playable, width_px, height_px, caption}`;
- `op = "wav"` — сырой PCM как wav (кодировщик модуля в пуле воркеров);
- `op = "storyboard"` (`args.count`) — видео, которое браузер не играет: раскадровка png (ключевые кадры модуля →
  раскадровка и png модуля картинок по имени; его нет — первый кадр сырьём не показать — отказ).

Ожидаемый отказ (не звук и не видео, битый файл, кадры не читаются, нет кодировщика картинок) — ответ-структура
`{'error': код}`; исключение — только поломка (неизвестная `op`). Эффекторам идёт сам чанк из кадра (`api.chunk`):
тело в память не копируется."""
from kernel.multimodal import EffectorExecutionError, EffectorRouteError
from modules.video_audio import formats, state

OPS = ('info', 'wav', 'storyboard')
STRUCT = 'application/vbdunit-intergentum-record'
NOT_MEDIA, BROKEN, NO_FRAMES, NO_IMAGES = 'not_media', 'broken', 'no_frames', 'failed'
#: Видео, которое браузер играет сам: контейнер и кодек видеодорожки.
_PLAYABLE_VIDEO = {('mp4', 'h264'), ('mov', 'h264'), ('mkv', 'vp8'), ('mkv', 'vp9'), ('webm', 'vp8'), ('webm', 'vp9')}


class _Refused(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _effector(name):
    return state.CTX.kernel_get_effector_atomic(name)


def _typed(chunk, fmt):
    if (chunk.type_hint or '').casefold() == fmt.hint:
        return chunk
    return state.CTX.kernel_copy_chunk_atomic(chunk, type_hint=fmt.hint)


async def _bytes(chunk):
    return bytes(await chunk.read_all_async())


async def _kind(chunk):
    if formats.is_pcm_hint(chunk.type_hint):
        return 'raw'
    fmt = formats.recognize(bytes(await chunk.read_async(0, min(formats.HEAD, chunk.size))))
    if fmt is None:
        raise _Refused(NOT_MEDIA)
    return fmt


async def _info(chunk):
    fmt = await _kind(chunk)
    if fmt == 'raw':
        return {'kind': 'audio', 'playable': False, 'width_px': 0, 'height_px': 0, 'caption': 'PCM'}
    if fmt.hint.startswith('audio/'):
        return {'kind': 'audio', 'playable': True, 'width_px': 0, 'height_px': 0, 'caption': fmt.title}
    found = await _effector('analyzer_video_info').invoke_async(_typed(chunk, fmt))
    if found['error']:
        raise _Refused(BROKEN)
    codecs = [track['codec'] for track in found['tracks'] if track['kind'] == 'video']
    playable = bool(codecs) and (found['container'], codecs[0]) in _PLAYABLE_VIDEO
    return {'kind': 'video', 'playable': playable, 'width_px': found['width_px'], 'height_px': found['height_px'],
            'caption': f'{fmt.title}, {codecs[0] if codecs else "—"}'}


async def _storyboard(chunk, count):
    fmt = await _kind(chunk)
    if fmt == 'raw' or not fmt.hint.startswith('video/'):
        raise _Refused(NOT_MEDIA)
    chunk = _typed(chunk, fmt)
    if not (await _effector('analyzer_video_is_decodable').invoke_async(chunk))['value']:
        raise _Refused(NO_FRAMES)
    raw = await _effector('converter_video_keyframes').invoke_async(chunk, {'count': max(1, min(64, count))})
    storyboard = _effector('processor_image_storyboard')
    if storyboard is not None:
        raw = await storyboard.invoke_async(raw)
    try:
        route = state.CTX.kernel_find_route_non_atomic('image/bgra8', 'image/png')
    except EffectorRouteError:
        raise _Refused(NO_IMAGES) from None
    made = await state.CTX.kernel_build_chain_atomic(route.names).run_async(raw)
    return made.type_hint, await _bytes(made)


async def render_media_view(chunk_id, op, args, api):
    """Публичная функция (асинхронная): `(content_type, payload)` — байты для браузера либо словарь."""
    if op not in OPS:
        raise ValueError(f'op is one of {", ".join(OPS)}, got {op!r}')
    chunk = api.chunk
    try:
        if op == 'info':
            return STRUCT, await _info(chunk)
        if op == 'wav':
            if not formats.is_pcm_hint(chunk.type_hint):
                raise _Refused(NOT_MEDIA)
            made = await _effector('encoder_audio_wav').invoke_async(chunk)
            return 'audio/wav', await _bytes(made)
        return await _storyboard(chunk, int(args.get('count', 9)))
    except _Refused as refusal:
        return STRUCT, {'error': refusal.code}
    except EffectorExecutionError:
        return STRUCT, {'error': BROKEN}


FUNCTIONS = (('render_media_view', render_media_view,
              'Бекенд просмотрщика звука и видео: сведения (играет ли браузер), сырой звук как wav, раскадровка '
              'видео, которое браузер не играет.'),)
