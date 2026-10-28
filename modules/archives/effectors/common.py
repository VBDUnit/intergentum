# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общее у эффекторов модуля (арх §9): предок пуловых сеансов, пределы времени, схемы.

Разбор, извлечение и сборка архивов — только в пуле воркеров (`pool_only`): чужой формат и тяжёлый счёт изолированы,
упавший разбор не роняет процесс системы и не держит его цикл событий. В процессе системы — только распознавание по
шапке и цена в контексте. Сеансы — сторона без ядра: класс находят по пути и процесс системы, и воркер.

Вход всех эффекторов модуля — любой бинарный чанк (`UNIVERSAL_BINARY`): архив узнаётся по байтам, а подсказка у
вложенного архива, вынутого из другого, — «двоичные данные» (решение владельца 28.10, В2). Так матрёшка вскрывается
нашими же эффекторами без копии чанка с другой подсказкой. Не архив — честный отказ кодом `not_archive`."""
from kernel.multimodal import AsyncSingleShotSession, Field, Schema

#: Пределы времени в худшем случае на типовой машине, секунды (арх 043 «Предел времени»): шапка — доли секунды;
#: оглавление и распаковка большого архива на чистом Python (RAR LZ ~2 МБ/с, PPMd ~0,1 МБ/с) — минуты.
HEAD_DURATION = 4.97
LIST_DURATION = 119.0
UNPACK_DURATION = 599.0
#: Ответ анализаторов модуля: значение и код ожидаемого отказа (`engine.Refusal`) с подробностью.
ANSWER = Schema((Field('value', 'any'), Field('error', 'any', default=None), Field('detail', 'str', default='')))
PASSWORD = Field('password', 'str', default='')


class ArchiveSession(AsyncSingleShotSession):
    """Предок пуловых сеансов модуля: открыть архив из чанка и отдать работу `run(архив, параметры)`; ожидаемый
    отказ — структура с кодом (у анализаторов) либо исключение `engine.Refusal` (у конвертеров и кодировщиков)."""

    #: Анализатор отдаёт отказ структурой; конвертер — исключением (у него выход — чанки).
    STRUCTURED = True

    async def process(self, input, parameters):
        from modules.archives import engine
        try:
            archive = engine.open_chunk(input, parameters.get('password'))
            try:
                return engine.guarded(self.run, archive, parameters)
            finally:
                archive.close()
        except engine.Refusal as refusal:
            if not self.STRUCTURED:
                raise
            return {'value': None, 'error': refusal.code, 'detail': refusal.detail}

    def run(self, archive, parameters):
        raise NotImplementedError(f'{type(self).__name__}: run is not defined')
