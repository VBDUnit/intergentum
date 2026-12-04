# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Действия вкладки «Перемотка» (ТЗ `TZ_module_recorder` §7.2; навык `modules/custom_tabs.md` §3.2; протокол gui
от 30.10 §1–§2).

Одна функция на все действия; `args` пришли из браузера — проверяются как вход тула. Пульт `action` не нужен: всё
здесь — пульт оператора (пауза, запись, перемотка, точки), а не действие в мире от имени человека. Служебные `op`
с префиксом `gui.` шлёт сам gui — ответ на них не читается."""
from modules.recorder import instant, model, pack, playback, seek, state
from modules.recorder.breakpoints import kinds
from modules.recorder.public import api

TAB = 'timeline'
GUI_PREFIX = 'gui.'


def _args(args, *names):
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ValueError('args — словарь')
    unknown = set(args) - set(names)
    if unknown:
        raise ValueError(f'лишние поля {sorted(unknown)}')
    return args


def _gui_event(op, args, context):
    if op in ('gui.window_gone', 'gui.world_view_ended'):
        try:
            window = playback.window_of(context)
            _, watched = state.WINDOWS.try_get(window)
            if (op == 'gui.window_gone' or watched is None or
                    (args.get('source') == watched.recording and context.get('world_view_intent', watched.intent) == watched.intent)):
                playback.forget(window)
            if op == 'gui.window_gone':
                instant.window_gone(context)
        except playback.PlaybackError:
            pass                                        # окно без пары gui/session — забывать нечего
    return None


async def gui_custom_tab_download(tab, ref, offset, size, context):
    """Байты файла, описанного ответом `recording_download` (договор gui, `server/tab_downloads.py`): окно архива записи
    `ref` с `offset` не больше `size`; пусто — конец."""
    if tab == TAB and isinstance(ref, str) and ref.startswith(instant.REF_PREFIX):
        return await instant.read(context, ref, offset, size)
    index = playback.index_of(ref) if isinstance(ref, str) else None
    if index is None:
        raise ValueError(f'записи {ref!r} нет')
    return await pack.read_archive(index, int(offset), int(size))


async def gui_custom_tab_call(tab, op, args, context, *, action=None):
    if isinstance(op, str) and op.startswith(GUI_PREFIX):
        return _gui_event(op, args, context)
    if tab != TAB:
        raise ValueError(f'у модуля записи нет вкладки {tab!r}')
    ctx = state.CTX
    if context.get('world_view_active') and op in (
            'pause', 'resume', 'record_start', 'record_stop', 'breakpoint_add', 'breakpoint_remove', 'breakpoint_toggle'):
        raise ValueError('команда доступна при показе живого мира')
    if op == 'play_start':
        _args(args)
        return playback.advance(context)
    if op == 'play_tick':
        token = _args(args, 'run').get('run')
        if not isinstance(token, str):
            raise ValueError('ожидался идентификатор воспроизведения')
        return playback.advance(context, token)
    if op == 'pause':
        _args(args)
        ctx.kernel_pause_world_atomic()
        return None
    if op == 'resume':
        _args(args)
        ctx.kernel_resume_world_atomic()
        return None
    if op == 'record_start':
        _args(args)
        return {'recording': await api.recorder_start_recording()}
    if op == 'record_stop':
        _args(args)
        await api.recorder_stop_recording()
        return None
    if op == 'recordings':
        found = _args(args, 'from', 'count')
        start = found.get('from', 0)
        scan = model.get('catalog_scan') or {}
        page = await api.recording_page(start, found.get('count', 50),
                                        refresh_archives=start == 0 and scan.get('phase') == 'ready')
        return dict(page, version=state.LIST_VERSION.get(), scan=model.get('catalog_scan'))
    if op == 'recordings_retry':
        _args(args)
        if (model.get('catalog_scan') or {}).get('phase') == 'error':
            from modules.recorder.handlers.lifecycle import scan_catalog
            model.set_values(catalog_scan={'phase': 'scanning'})
            try:
                ctx.kernel_spawn_task_non_atomic(scan_catalog, name='recorder: повторное чтение каталога')
            except Exception as error:
                model.set_values(catalog_scan={'phase': 'error', 'error': str(error)})
                raise
        return None
    if op == 'recording_pack':
        return await api.recorder_pack_recording(_args(args, 'recording').get('recording'))
    if op == 'recording_download':
        return await api.recorder_download_recording(_args(args, 'recording').get('recording'))
    if op == 'instant_start':
        _args(args)
        return await instant.start(context)
    if op == 'instant_current':
        _args(args)
        return instant.current(context)
    if op == 'instant_status':
        return instant.status(context, _args(args, 'ref').get('ref'))
    if op == 'instant_download':
        return instant.describe(context, _args(args, 'ref').get('ref'))
    if op == 'recording_delete':
        await api.recorder_delete_recording(_args(args, 'recording').get('recording'))
        return None
    if op == 'play_open':
        found = _args(args, 'recording', 'position')
        async with state.OPERATIONS.held(state.alive):
            return await playback.open_recording(context, found.get('recording'), found.get('position'))
    if op == 'play_seek':
        found = _args(args, 'position', 'time', 'source', 'epoch')
        if 'source' in found or 'epoch' in found:
            _, watched, _ = playback.current(context)
            if (found.get('source'), found.get('epoch')) != (watched.recording, watched.epoch):
                raise ValueError('источник перемотки сменился')
        return playback.seek(context, found.get('position'), found.get('time'))
    if op == 'play_step':
        return playback.step(context, _args(args, 'delta').get('delta'))
    if op == 'play_close':
        _args(args)
        return playback.close(context)
    if op == 'play_return_here':
        _args(args)
        async with state.OPERATIONS.held(state.alive):
            _, watch, _ = playback.current(context)
            shown = context.get('world_view_shown')
            if not isinstance(shown, dict) or shown.get('source') != watch.recording or shown.get('position') != {'at': watch.position, 'epoch': watch.epoch}:
                raise ValueError('play_return_here: выбранный кадр ещё не показан')
            summary = await seek.return_here(watch.recording, watch.position)
            playback.forget(playback.window_of(context))
        return {'world_view': None, 'seek': summary}
    if op == 'breakpoint_add':
        return {'id': api.recorder_set_breakpoint(args)}
    if op == 'breakpoint_remove':
        api.recorder_remove_breakpoint(_args(args, 'id').get('id'))
        return None
    if op == 'breakpoint_toggle':
        found = _args(args, 'id', 'enabled')
        api.recorder_toggle_breakpoint(found.get('id'), found.get('enabled'))
        return None
    if op == 'whoami':
        _args(args)
        return {'window': playback.key_of(playback.window_of(context))}
    if op == 'breakpoint_kinds':
        _args(args)
        return kinds.kinds_value()
    raise ValueError(f'вкладка {tab}: неизвестное действие {op!r}')
