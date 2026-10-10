# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Режимы укладки — данные, которые задаёт вызывающий (заход 1.11а; `design_structural_serialization.md` §3.1).

Адресат обязателен и решает, что допустимо: ссылка на СОБСТВЕННЫЙ файл системы живёт ровно столько, сколько
удержание менеджера блоков отправителя, поэтому допустима только читателю, который закончит внутри удержания и
сообщит об этом — процессу без ядра (воркер). Процесс с ядром своп чужого ядра источником не берёт (концепт
010), файл снимка переживает удержание — им тела из собственных файлов идут только байтами. Ссылка на ЧУЖОЙ файл
допустима всем: наша система его не удаляет, правду о нём говорит отпечаток. Горячее тело — всегда байтами.
"""
import dataclasses

from kernel.serialization.structural.registry import PackModesError

RECIPIENT_PROCESS_WITHOUT_KERNEL = 'process_without_kernel'
RECIPIENT_PROCESS_WITH_KERNEL = 'process_with_kernel'
RECIPIENT_DURABLE_STORAGE = 'durable_storage'
RECIPIENTS = (RECIPIENT_PROCESS_WITHOUT_KERNEL, RECIPIENT_PROCESS_WITH_KERNEL, RECIPIENT_DURABLE_STORAGE)

BODY_BYTES = 'bytes'
BODY_FILE_REF = 'file_ref'
BODY_FORMS = (BODY_BYTES, BODY_FILE_REF)

META_ALL = 'all'
META_VISIBLE = 'visible'
META_AREAS_MODES = (META_ALL, META_VISIBLE)


@dataclasses.dataclass(frozen=True, slots=True)
class PackModes:
    """Режимы одной передачи: адресат; форма тела в собственном файле системы и в чужом файле; дедупликация тел;
    какие области меты едут; сохранять ли идентификаторы; порог размера тела для ссылки (`None` — настройка ядра)."""

    recipient: str
    own_file_body: str = BODY_BYTES
    foreign_file_body: str = BODY_BYTES
    dedup_bodies: bool = True
    meta_areas: str = META_ALL
    keep_ids: bool = True
    file_ref_threshold: int | None = None
    #: Рождать ли ленивый идентификатор сущности при укладке (сторона с ядром): снимок (1.15б) идентификаторов не
    #: рождает — укладка не меняет мир, получатель родит свой при загрузке.
    generate_ids: bool = True

    def __post_init__(self):
        if self.recipient not in RECIPIENTS:
            raise PackModesError(f'адресат укладки — один из {RECIPIENTS}, получено {self.recipient!r}')
        for name in ('own_file_body', 'foreign_file_body'):
            if getattr(self, name) not in BODY_FORMS:
                raise PackModesError(f'{name} — одна из форм {BODY_FORMS}, получено {getattr(self, name)!r}')
        if self.meta_areas not in META_AREAS_MODES:
            raise PackModesError(f'meta_areas — одно из {META_AREAS_MODES}, получено {self.meta_areas!r}')
        for name in ('dedup_bodies', 'keep_ids', 'generate_ids'):
            if not isinstance(getattr(self, name), bool):
                raise PackModesError(f'{name} — булево, получено {getattr(self, name)!r}')
        threshold = self.file_ref_threshold
        if threshold is not None and (type(threshold) is not int or threshold < 0):
            raise PackModesError(f'file_ref_threshold — целое ≥ 0 байт или None, получено {threshold!r}')
        if self.own_file_body == BODY_FILE_REF and self.recipient != RECIPIENT_PROCESS_WITHOUT_KERNEL:
            raise PackModesError(f'тело из собственного файла системы ссылкой — только процессу без ядра: ссылка живёт '
                                 f'лишь пока живо удержание отправителя, а адресат {self.recipient!r} его переживает '
                                 f'(и своп чужого ядра источником не берёт — концепт 010); укладывай байтами')
