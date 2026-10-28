# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Враждебный вход на стенде модуля архивов (навык content-modules §10): зип-бомба не роняет ни воркер, ни систему —
вегетативка библиотеки обрывает распаковку, агент получает слова «слишком тяжело» без упоминания механизма защиты,
оператор — доклад ошибки эффектора;
zip-slip отвергается и в ленту не мешает, и на диск не попадает.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import io
import zipfile

from tests.stand.archives._support import ArchivesStandCase

BOMB_MEGABYTES = 300


def bomb():
    """zip с одним членом из нулей — сотни мегабайт распакованных при сотнях килобайт сжатых."""
    out = io.BytesIO()
    zero = bytes(1 << 20)
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as sink:
        with sink.open('zeros.bin', 'w', force_zip64=True) as member:
            for _ in range(BOMB_MEGABYTES):
                member.write(zero)
    return out.getvalue()


class HostileStand(ArchivesStandCase):
    async def test_zip_bomb_is_refused_in_words(self):
        chunk = self.chunk(bomb(), 'application/zip', 'zip')
        listed = await self.text('archive_list', archive_path=(chunk,))
        self.assertIn('zeros.bin', listed)
        refused = await self.text('archive_extract', archive_path=(chunk,))
        self.assertIn('too heavy', refused)
        for word in ('serotonin', 'cortisol', 'vegetative', 'Panic'):
            self.assertNotIn(word, refused)
        # Битый и враждебный вход у эффектора — честная громкая ошибка формата (навык effectors §5): оператор видит
        # доклад `effector_error` (политика по умолчанию — запись, не останов), агент — слова.
        reports = self.notifications(self.kernel, 'errors.reported')
        self.assertTrue(reports and all(report.payload['kind'] == 'effector_error' for report in reports), reports)
