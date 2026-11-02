# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Бекенд просмотрщика звука и видео (арх §6, §8): публичная функция `render_media_view` — сведения «играет ли
браузер», сырой звук как wav, ожидаемые отказы структурой.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from tests.stand.video_audio._support import MODULE, VideoAudioStandCase


class _Api:
    """Чанк из кадра — в форме договора gui (`api.chunk`, `api.type_hint`)."""

    def __init__(self, chunk):
        self.chunk = chunk
        self.type_hint = chunk.type_hint
        self.size = chunk.size


class ViewerStand(VideoAudioStandCase):
    async def view(self, chunk, op, args=None):
        return await self.kernel.modules.kernel_call_module_function_async(
            MODULE, 'render_media_view', str(chunk.id.value), op, args or {}, _Api(chunk))

    async def test_info_wav_and_refusals(self):
        _, info = await self.view(self.golden('video.mp4', 'video/mp4'), 'info')
        self.assertEqual((info['kind'], info['playable'], info['width_px']), ('video', True, 320))
        _, info = await self.view(self.golden('video.ts', 'video/mp2t'), 'info')
        self.assertFalse(info['playable'])
        _, info = await self.view(self.mp3(), 'info')
        self.assertEqual((info['kind'], info['playable']), ('audio', True))
        raw = await self.effector('decoder_audio_wav').invoke_async(self.wav())
        kind, data = await self.view(raw, 'wav')
        self.assertEqual((kind, data[:4]), ('audio/wav', b'RIFF'))
        _, refusal = await self.view(self.chunk(b'plain text, not media' * 10, 'video/mp4'), 'info')
        self.assertEqual(refusal, {'error': 'not_media'})
        _, refusal = await self.view(self.golden('video.ts', 'video/mp2t'), 'storyboard')
        self.assertEqual(refusal, {'error': 'failed'})          # модуля картинок на стенде нет — png не сделать
