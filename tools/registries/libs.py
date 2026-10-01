# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Реестр либ: строится по фактическим папкам kernel/lib/<либа>/ и modules/<модуль>/lib/<либа>/.

Из шапки либы (файл LIB.toml в папке либы: name, version, source_repo, mirrors, binary_paths, status)
берётся описание; либа без LIB.toml попадает в реестр с пометкой «без паспорта» — это нарушение,
которое видно в реестре. Одна либа в нескольких модулях — несколько строк с одной версией;
расхождение версий копий подсвечивается.
"""
import os, glob, tomllib

def _read_passport(lib_dir):
    p = os.path.join(lib_dir, 'LIB.toml')
    if not os.path.exists(p):
        return None
    with open(p, 'rb') as f:
        return tomllib.load(f)

def update(root: str) -> str:
    rows = []
    for host, pattern in (('kernel', 'kernel/lib/*/'), ('module', 'modules/*/lib/*/')):
        for d in sorted(glob.glob(os.path.join(root, pattern))):
            lib = os.path.basename(os.path.normpath(d))
            if lib.startswith(('_', '.')):
                continue        # `__pycache__` и служебные папки — не либы: результат один на чистом и грязном дереве
            holder = 'kernel' if host == 'kernel' else os.path.basename(os.path.dirname(os.path.dirname(os.path.normpath(d))))
            pp = _read_passport(d)
            rows.append({'lib': lib, 'holder': holder, 'version': (pp or {}).get('version', '—'),
                         'repo': (pp or {}).get('source_repo', '—'), 'status': (pp or {}).get('status', '—'),
                         'passport': 'да' if pp else 'НЕТ'})
    # расхождение версий копий
    by_lib = {}
    for r in rows: by_lib.setdefault(r['lib'], set()).add(r['version'])
    out_dir = os.path.join(root, 'docs_ru', 'dev', 'registries'); os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, 'LIBS.md')
    lines = ['# Реестр либ (генерируется `tools/registries/libs.py`; руками не править)', '',
             '| Либа | Носитель | Версия | Репо | Статус | Паспорт | Расхождение копий |', '|---|---|---|---|---|---|---|']
    for r in rows:
        div = 'ДА' if len(by_lib[r['lib']]) > 1 else ''
        lines.append(f"| {r['lib']} | {r['holder']} | {r['version']} | {r['repo']} | {r['status']} | {r['passport']} | {div} |")
    if not rows:
        lines.append('| — | — | — | — | — | — | — |')
    lines += ['', '## Ожидаемые либы (план; переезжают в таблицу по мере появления папок)', '',
              '- `kernel/lib/`: валидатор TOML и мини-писатель TOML. Сериализации 078 здесь НЕТ: вердикт архитектора '
              '(ревизия захода 04) — 078 не либа, а формат ядра (снимки, слоты глобальных, рамки stdio, протокол пула, '
              'состояние модулей); её код живёт компонентом `kernel/serialization/`, заход 1.7 фазы 1. Код Typhon-сессии '
              'для safe_shell — зеркало safe_shell и источник для переноса при 1.7; зеркало JS — фаза 6; тест-набор канона '
              'один на все зеркала.',
              '- Typhon: FAT32 виртуальных дисков (files), safe_shell / виртуальная командная строка, TyphonRegex, TyphonLight, TyphonHeavy.',
              '- Контент: изображения; документы (рендеринг docx/xlsx/pptx — docx добивается); архивы (zip/rar3/rar5, непрерывные, многотомные); аудио (mp3/flac/aac); h264 (пилится); 3D (3ds max + SolidWorks-подобное, CAD — близко к завершению); matplotlib-подобные графики + TeX-формулы; QR (распознавание + рендеринг); html→md (`extractor_text_html` для universal_access — готова).',
              '- Заморожено: моделирование электрических схем.',
              '', 'Правило копий: одна либа в нескольких модулях — одинаковый код одной версии; правится в репо либы и вливается механически; расхождение версий — столбец справа.']
    with open(out, 'w', encoding='utf-8') as f: f.write('\n'.join(lines) + '\n')
    return out
