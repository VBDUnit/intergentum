# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы модуля видео и звука (арх §7) — по родам работы; `all_tools(settings)` собирает пары «дескриптор, тело» для
регистрации в `main.py` и для воскрешения после снимка (`snapshot.py`)."""


def all_tools(settings):
    from modules.video_audio.tools import audio, measure, video
    return list(audio.tools(settings)) + list(measure.tools(settings)) + list(video.tools(settings))
