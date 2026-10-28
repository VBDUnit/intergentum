# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.safety.content_policy — проверки содержимого, активные всегда.

В отличие от path_policy (спит при выдаче в память — traversal некуда делать),
content_policy активна и на диск, и в память: «LFH врёт про CD» и «данные побились»
— свойство архива, а не судьбы выхода. Соблазн «в память — значит безопасно,
отключаем проверки» — дыра: расхождение заголовков в памяти так же опасно.

Что здесь:
  * strict-сверка расхождений между источниками истины (для ZIP — LFH↔CD);
  * верификация контрольных сумм (CRC32) после чтения члена;
  * реакция на структурные аномалии (данные после конца индекса, дубли индекса,
    члены, чьи данные перекрываются).

Гормоны сюда не лезут — это жёсткие стены content-класса. Нарушение → CorruptArchive
(битость/подмена структуры), в отличие от UnsafeMember (побег на диск, path-класс).
"""

import zlib

from ..exceptions import CorruptArchive


class ContentPolicy:
    """Политика проверки содержимого. strict=True (дефолт) — любое расхождение
    источников/битость → CorruptArchive, а не «тихо извлекли по одной из версий».
    """

    __slots__ = ("strict", "verify_crc")

    def __init__(self, strict=True, verify_crc=True):
        self.strict = strict
        self.verify_crc = verify_crc

    def check_field_agreement(self, field, lfh_value, cd_value, member=""):
        """Сверить одно поле между локальным заголовком (LFH) и central directory
        (CD). Расхождение в strict → CorruptArchive (заголовки врут друг про друга).

        В нестрогом режиме расхождение допускается, но АВТОРИТЕТ — за CD (это
        индекс, по нему извлекают), возвращаем cd_value.
        """
        if lfh_value != cd_value:
            if self.strict:
                raise CorruptArchive(
                    "header mismatch in {0!r}: LFH.{1}={2!r} != CD.{1}={3!r}".format(
                        member, field, lfh_value, cd_value))
        return cd_value

    def check_no_trailing_data(self, eocd_end, file_size):
        """Данные после EOCD — аномалия (файл-полиглот, спрятанный довесок).
        В strict → CorruptArchive."""
        if self.strict and file_size is not None and file_size > eocd_end:
            extra = file_size - eocd_end
            raise CorruptArchive(
                "{0} extra bytes after end of central directory".format(extra))

    def check_single_eocd(self, eocd_count):
        """Несколько EOCD — попытка сбить парсер. В strict → CorruptArchive."""
        if self.strict and eocd_count > 1:
            raise CorruptArchive(
                "{0} end-of-central-directory records found".format(eocd_count))

    def check_no_overlap(self, spans, limit):
        """Данные членов не должны перекрываться: записи формата идут друг за
        другом. spans — (начало, нижняя оценка длины) для каждого члена; limit —
        где кончается область данных. Несколько записей индекса на одни и те же
        байты — приём бомбы с перекрытием, а не честный архив. В strict →
        CorruptArchive."""
        if not self.strict:
            return
        ordered = sorted(spans)
        for i, (start, length) in enumerate(ordered):
            end = start + length
            nxt = ordered[i + 1][0] if i + 1 < len(ordered) else limit
            if end > nxt:
                raise CorruptArchive(
                    "member data at offset {0} overlaps the next record at {1}".format(
                        start, nxt))

    def verify_crc32(self, data, expected_crc, member=""):
        """Проверить CRC32 распакованных данных члена. Несовпадение → CorruptArchive
        (битость/подмена). Пропускается, если verify_crc выключен или expected=0
        (не все члены несут CRC — например, потоковые с data descriptor до чтения)."""
        if not self.verify_crc or expected_crc is None:
            return
        actual = zlib.crc32(data) & 0xFFFFFFFF
        if actual != (expected_crc & 0xFFFFFFFF):
            raise CorruptArchive(
                "CRC32 mismatch in {0!r}: got {1:#010x}, "
                "expected {2:#010x}".format(member, actual, expected_crc))


class Crc32Checker:
    """Инкрементальный CRC32 для ПОТОКОВОЙ верификации (не копим весь член в память
    ради проверки). Кормим чанками по мере выдачи, в конце сверяем."""

    __slots__ = ("_crc", "_expected", "_member", "_policy")

    def __init__(self, expected_crc, member, policy):
        self._crc = 0
        self._expected = expected_crc
        self._member = member
        self._policy = policy

    def update(self, chunk):
        self._crc = zlib.crc32(chunk, self._crc) & 0xFFFFFFFF

    def finalize(self):
        """Сверить накопленный CRC. Несовпадение → CorruptArchive."""
        if not self._policy.verify_crc or self._expected is None:
            return
        if self._crc != (self._expected & 0xFFFFFFFF):
            raise CorruptArchive(
                "CRC32 mismatch in {0!r}: got {1:#010x}, "
                "expected {2:#010x}".format(
                    self._member, self._crc, self._expected))
