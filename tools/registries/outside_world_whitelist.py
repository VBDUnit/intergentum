# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Реестр поимённого белого списка «мимо актов» (концепт и арх 041, правило 1; ТЗ 1.15ж, пакет 6.3): строки и
контрольная сумма — из `tools/lint/outside_world_whitelist.py`, единственного источника."""
import importlib.util
import os


def update(root: str) -> str:
    spec = importlib.util.spec_from_file_location('outside_world_whitelist',
                                                  os.path.join(root, 'tools', 'lint', 'outside_world_whitelist.py'))
    table = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(table)
    out_dir = os.path.join(root, 'docs_ru', 'dev', 'registries')
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, 'OUTSIDE_WORLD_WHITELIST.md')
    lines = ['# Белый список «мимо актов» (генерируется `tools/registries/outside_world_whitelist.py`; руками не править)',
             '', f'Контрольная сумма: `{table.CHECKSUM}`', '',
             '| Файл | Функция | Зачем мимо актов | Основание |', '|---|---|---|---|']
    for path, function, why, source in table.WHITELIST:
        lines.append(f'| `{path}` | `{function}` | {why} | {source} |')
    with open(out, 'w', encoding='utf-8') as handle:
        handle.write('\n'.join(lines) + '\n')
    return out
