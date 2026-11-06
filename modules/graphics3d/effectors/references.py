# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Какие соседи нужны многофайловому файлу (арх §7.7: соседей по пути собирает `import_model`) — анализатор в пуле.

Ссылки на соседей разбирает сам кодек либы — им же файл потом и читается, поэтому список ровно тот, что ему нужен:
`analyzer_model_references` декодирует файл, отдавая кодеку уже найденных соседей (`resources`), и записывает, о каких
ещё он спросил (относительные пути после проверки либы `safe_relative`: из папки файла наружу кодек не просит). Ответ
— `{value: [путь, …]}` — ещё не найденные. У OBJ карты материалов видны только после прочитанного `.mtl`, поэтому тул
спрашивает повторно, пока список не перестанет расти; glTF без соседа обрывается на первом недостающем — тогда круг
даёт по одному соседу."""
from kernel.multimodal import EXECUTION_POOL_ONLY, Analyzer, Field, Schema
from modules.graphics3d import formats
from modules.graphics3d.effectors.common import CODEC_DURATION, Micro3dSession, body, limits
from modules.graphics3d.lib import micro3d
from modules.graphics3d.lib.micro3d.core.errors import DecodeError, MalformedError
from modules.graphics3d.lib.micro3d.io import common as io_common


class ReferencesSession(Micro3dSession):
    async def run(self, input, parameters, caught):
        fmt = formats.BY_HINT[(input.type_hint or '').casefold()]
        known = dict(parameters.get('resources') or {})
        asked = []

        def source(relative):
            if relative in known:
                return bytes(known[relative])
            if relative not in asked:
                asked.append(relative)
            raise MalformedError(f'neighbour {relative!r} is not given yet')

        try:
            io_common.FORMATS[fmt.lib].decode(await body(input), scene=micro3d.Scene(limits=limits(parameters)),
                                              resources=io_common.Resolver(source))
        except (MalformedError, DecodeError):
            pass        # glTF без соседа обрывается на первом же — его имя уже записано; битый файл скажет декодер
        return {'value': asked}


def effectors(settings):
    return [Analyzer(name='analyzer_model_references', session=ReferencesSession, execution=EXECUTION_POOL_ONLY,
                     input_types=tuple(fmt.hint for fmt in formats.MODELS if fmt.files),
                     parameters=(Field('resources', 'dict', default={}),
                                 Field('multiplier', 'float', default=float(settings.limits.multiplier))),
                     output_schema=Schema((Field('value', 'list'),)), routable=False, cost=200,
                     max_duration=CODEC_DURATION)]
