# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Режимы укладки — данные, которые задаёт вызывающий (заход 1.11а; `design_structural_serialization.md` §3.1).

Адресат обязателен и решает, что допустимо: ссылка на СОБСТВЕННЫЙ файл системы живёт ровно столько, сколько
удержание менеджера блоков отправителя, поэтому допустима только читателю, который закончит внутри удержания и
сообщит об этом — процессу без ядра (воркер) либо, с 1.15е (§2.9; вердикт В3), процессу с ядром на той же машине
**под удержанием с подтверждением** (`hold_until_adopted`): отправитель держит скоупы до запроса «тело усыновлено»
или дедлайна, получатель рождает блок КОПИЕЙ в свой своп — своп чужого ядра источником не берёт (концепт 010).
Файл снимка переживает удержание — хранилищу тела из собственных файлов идут только байтами. Ссылка на ЧУЖОЙ файл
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
    #: Ссылка на собственный файл адресату с ядром — только с обещанием держать скоупы до подтверждения получателя
    #: (канал миров на одной машине, 1.15е §2.9); форма режима, обещание исполняет вызывающий.
    hold_until_adopted: bool = False

    def __post_init__(self):
        if self.recipient not in RECIPIENTS:
            raise PackModesError(f'адресат укладки — один из {RECIPIENTS}, получено {self.recipient!r}')
        for name in ('own_file_body', 'foreign_file_body'):
            if getattr(self, name) not in BODY_FORMS:
                raise PackModesError(f'{name} — одна из форм {BODY_FORMS}, получено {getattr(self, name)!r}')
        if self.meta_areas not in META_AREAS_MODES:
            raise PackModesError(f'meta_areas — одно из {META_AREAS_MODES}, получено {self.meta_areas!r}')
        for name in ('dedup_bodies', 'keep_ids', 'generate_ids', 'hold_until_adopted'):
            if not isinstance(getattr(self, name), bool):
                raise PackModesError(f'{name} — булево, получено {getattr(self, name)!r}')
        threshold = self.file_ref_threshold
        if threshold is not None and (type(threshold) is not int or threshold < 0):
            raise PackModesError(f'file_ref_threshold — целое ≥ 0 байт или None, получено {threshold!r}')
        if self.own_file_body == BODY_FILE_REF and self.recipient == RECIPIENT_DURABLE_STORAGE:
            raise PackModesError(f'тело из собственного файла системы ссылкой — не адресату {self.recipient!r}: файл '
                                 f'снимка переживает удержание отправителя; укладывай байтами')
        if (self.own_file_body == BODY_FILE_REF and self.recipient == RECIPIENT_PROCESS_WITH_KERNEL
                and not self.hold_until_adopted):
            raise PackModesError(f'тело из собственного файла системы ссылкой адресату {self.recipient!r} — только под '
                                 f'удержанием с подтверждением (hold_until_adopted=True, 1.15е §2.9): ссылка живёт лишь '
                                 f'пока живо удержание отправителя; иначе укладывай байтами')
