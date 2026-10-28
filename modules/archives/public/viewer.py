# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Бекенд-часть просмотрщика архивов — публичная функция `render_archive_view` (арх §6, §8, v26.136): дереву нужно
оглавление, читать его — работа анализатора в пуле воркеров, а дверь к эффекторам — у модуля. Показывает только
структуру; содержимое членов не распаковывается (вердикт архитектора: показ не стоит операции над недоверенным).

Операции кадра:
- `tree` (`args.max_depth?`, `args.dirs_only?`) — члены списком `{name, size, is_dir, kind, encrypted}`;
- `info` — формат, число файлов, суммарный размер, зашифрованы ли заголовки или члены.

Ожидаемый отказ (не архив, нужен пароль, битый) — ответ-структура `{'error': код}`: кадр пишет человеку свою надпись
по коду. Исключение — только поломка (неизвестная `op`).

Тело чанка gui отдаёт только чтением (`api.read_all_async`), самого чанка — нет: архив для оглавления копируется в
память процесса (как у просмотрщика документов)."""
from modules.archives import engine, formats, state

OPS = ('tree', 'info')
STRUCT = 'application/x-fmaos-record'


async def _chunk(api):
    data = bytes(await api.read_all_async())
    return state.CTX.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint=api.type_hint, extension='bin')


async def render_archive_view(chunk_id, op, args, api):
    """Публичная функция (асинхронная): `(content_type, словарь)`."""
    if op not in OPS:
        raise ValueError(f'op is one of {", ".join(OPS)}, got {op!r}')
    chunk = await _chunk(api)
    if await formats.recognize_chunk(chunk) is None:
        return STRUCT, {'error': engine.NOT_ARCHIVE}
    found = await state.CTX.kernel_get_effector_atomic('analyzer_archive_structure').invoke_async(
        chunk, {'depth': engine.RECURSIVE})
    if found.get('error') is not None:
        return STRUCT, {'error': found.get('error')}
    members, about = found['value']['members'], found['value']['about']
    files = [member for member in members if not member['is_dir']]
    if op == 'info':
        return STRUCT, {'format': about['format'], 'file_count': len(files),
                        'size_bytes': sum(member['size'] or 0 for member in files),
                        'headers_encrypted': about['headers_encrypted'],
                        'has_encrypted': any(member['encrypted'] for member in files)}
    dirs_only = bool(args.get('dirs_only', False))
    depth = args.get('max_depth')
    shown = []
    for member in members:
        level = member['name'].rstrip('/').count('/')
        if dirs_only and not member['is_dir'] or depth is not None and level >= int(depth):
            continue
        shown.append({'name': member['name'], 'size': member['size'], 'is_dir': member['is_dir'],
                      'kind': member['kind'], 'encrypted': member['encrypted']})
    return STRUCT, {'members': shown, 'format': about['format']}


FUNCTIONS = (('render_archive_view', render_archive_view,
              'Бекенд просмотрщика архивов: дерево членов и сведения об архиве, без распаковки.'),)
