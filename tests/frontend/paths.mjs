// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Пути тестов фронтенда: исходники — modules/gui/frontend; golden-кадры ядра — tests/golden/snapshots (данные канона,
// общие с ядром, не копии); эталоны их разбора читателем ядра — snapshot_refs (tools/frontend_ref078/dump.py);
// векторы 078 фронтенда — vectors.
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

export const HERE = dirname(fileURLToPath(import.meta.url));
export const REPO = join(HERE, '..', '..');
export const FRONTEND = join(REPO, 'modules', 'gui', 'frontend');
export const GOLDEN = join(REPO, 'tests', 'golden', 'snapshots');
export const REFS = join(HERE, 'snapshot_refs');
export const VECTORS = join(HERE, 'vectors');
