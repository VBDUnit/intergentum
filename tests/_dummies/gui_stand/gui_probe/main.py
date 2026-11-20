# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Подставной модуль-пробник стенда модуля gui: кладёт в `.gui` вкладку, меню, палитру, рассказ о себе, субтитры,
анонсы, тексты и один битый файл; регистрирует функции договора. Тест читает `CALLS` и управляет `SLOW`.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from sync.async_floor import AsyncManualResetEvent

CALLS = []
#: Подписчики на «набор элементов палитры изменился» (пара функций — атомарная, решение архитектора 23.10).
LISTENERS = []
CATALOG_LISTENERS = []
#: Медленный ответ о состоянии меню: ждёт, пока тест взведёт.
SLOW = AsyncManualResetEvent(name='gui-probe-slow')
_NAMES = []
#: Вызовы бекенда пробного просмотрщика (тест кеша ответов).
VIEW_CALLS = []
#: Контекст пробника — бекенд просмотрщика читает файлы им, как любой код модуля.
_CTX = [None]
#: Модель пробной вкладки `counter`: ключ → значение; версия изменения каждого ключа; часы версий. Состояние модуля в
#: кадрах — I `{v, model}`, P `{v, set}` (ключи, изменённые после версии прошлого кадра этого контекста захвата).
_MODEL = {}
_VERSIONS = {}
_CLOCK = [0]
#: Вызовы функции вкладки (тест).
TAB_CALLS = []
#: Щелчки в дереве файлов (тест): (запись, щелчок, контекст).
TREE_CLICKS = []
#: Источники кадров мира для окна (тест кладёт байты кадров): имя → список кадров (первый — I, дальше P).
SOURCES = {}
#: Тела: знак → байты.
BODIES = {}
#: Сколько кадров отдавать за один ответ (проверка `more`).
FRAMES_PER_ANSWER = [16]
#: Вызовы `gui_world_view_frames`: (источник, курсор, цель).
FRAME_CALLS = []


def _always():
    return True


async def gui_activity_settings_get(activity_id, tab, context):
    CALLS.append(('get', activity_id, tab, dict(context)))
    return {'level': {'value': 3, 'source': 'own', 'base': 1}}


async def gui_activity_setting_get(activity_id, tab, key, context):
    return {'value': 3}


async def gui_activity_settings_set(activity_id, tab, changes, reset, context):
    CALLS.append(('set', activity_id, tab, dict(changes), list(reset)))
    return {key: None for key in changes}


async def gui_activity_menu_state(activity_id, items, context):
    CALLS.append(('state', activity_id, list(items)))
    if 'slow' in items:
        await SLOW.wait(_always)
    return {'items': {item: {'visible': True, 'enabled': True, 'note': None} for item in items}}


async def gui_activity_menu_click(activity_id, item, context, *, action=None):
    CALLS.append(('click', activity_id, item))
    if item == 'printed':
        outcome = await action.run_tool_async('send_message_interroom', {'target_activity_id': activity_id.value,
                                                                   'text': 'printed by probe'})
        return None if outcome['status'] == 'done' else outcome['reason']
    if item == 'broken':
        raise KeyError('probe bug')
    return 'refused by probe' if item == 'refuse' else None


async def gui_palette_items(palette, context):
    return [{'id': 'one', 'title': 'One', 'text': 'the first'}]


async def gui_palette_targets(palette, item, candidates, context):
    CALLS.append(('targets', palette, item, list(candidates)))
    return {'allow': list(candidates) + ['agent_from_nowhere']}


async def gui_palette_drop(palette, item, activity, context):
    """Бросок: `say` — одно сообщение цели; `chain` — сообщение и следующий вызов со ссылкой на рождённого первым
    (`send_message` никого не рождает — цепочка честно остановится на `"$1"`); `nope` — отказ модуля."""
    CALLS.append(('drop', palette, item, activity))
    send = {'tool': 'send_message_interroom', 'args': {'target_activity_id': activity.value, 'text': f'dropped {item}'}}
    if item == 'say':
        return {'calls': [send]}
    if item == 'chain':
        return {'calls': [send, {'tool': 'send_message_interroom', 'args': {'target_activity_id': '$1', 'text': 'x'}}]}
    return {'error': 'probe says no'}


async def gui_probe_view_render(chunk_id, op, args, api):
    """Бекенд пробного просмотрщика `probe_view` — публичная функция пробника (решение владельца 28.10: бекенд-часть —
    только публичная функция модуля). Страница — байтами, сведения — структурой, `boom` — поломка, `slow` — долго,
    `file` — файл машины своим контекстом, как любой код модуля (окно, сведения, папка — актами `fs.*`)."""
    import asyncio
    VIEW_CALLS.append((chunk_id, op))
    if op == 'boom':
        raise RuntimeError('probe viewer broke')
    if op == 'slow':
        await asyncio.sleep(5)
    if op == 'file':
        return 'struct', await _probe_file(args)
    if op == 'info':
        return 'struct', {'size': api.size, 'head': await api.read_async(0, 4), 'language': args.get('language')}
    return 'image/png', b'page-' + str(args.get('page', 0)).encode()


async def _act(name, *args):
    return (await _CTX[0].kernel_get_act_atomic(name).run_async(*args)).value


async def _probe_file(args):
    path = args['path']
    try:
        raw = await _act('fs.file.info_async', path)
        info = {'size': raw[0], 'is_dir': raw[3], 'is_file': raw[4]}
    except FileNotFoundError:
        info = None
    found = info is not None
    return {'info': info,
            'window': bytes(await _act('fs.binary.read_async', path, 2, 3)) if found else None,
            'whole': bytes(await _act('fs.file.read_async', path)) if found else None,
            'listing': [entry[0] for entry in await _act('fs.dir.list_async', args['dir'])] if 'dir' in args else None}


async def gui_probe_viewer_render(chunk_id, op, args, api):
    """Бекенд просмотрщика публичной функцией (арх gui §8): `api` — от gui."""
    if op == 'meta':
        return 'struct', {'meta': api.meta()}
    if op == 'chunk':
        return 'struct', {'same': api.chunk.id.value == chunk_id, 'size': api.chunk.size}
    return 'text/plain', f'fn {op} {api.size}'.encode()


def _model_set(key, value):
    _CLOCK[0] += 1
    _MODEL[key] = value
    _VERSIONS[key] = _CLOCK[0]


async def gui_custom_tab_call(tab, op, args, context, *, action=None):
    """Вкладка `counter`: `set {key, value}` — значение модели; `press` — счётчик нажатий; `say {target}` — сообщение
    цели пультом; `boom` — поломка."""
    TAB_CALLS.append((tab, op, args, dict(context)))
    if op == 'set':
        _model_set(str(args['key']), args['value'])
        return {'v': _CLOCK[0]}
    if op == 'press':
        _model_set('presses', _MODEL.get('presses', 0) + 1)
        return {'presses': _MODEL['presses']}
    if op == 'say':
        outcome = await action.run_tool_async('send_message_interroom', {'target_activity_id': args['target'],
                                                                         'text': 'said by tab'})
        return outcome['status']
    if op == 'boom':
        raise RuntimeError('probe tab broke')
    if op == 'watch':
        return {'world_view': {'source': args['source'], 'position': args['position'],
                               'banner': {'ru': 'пробник', 'en': 'probe'}, 'button': {'ru': 'назад', 'en': 'back'}}}
    if op == 'stop':
        return {'world_view': None}
    if op == 'file':
        return {'download': {'ref': (args.get('kind', 'blob'), args['size']), 'name': args.get('name', 'дамп.bin'), 'size': args['size'],
                             'type': 'application/x-xz'}}
    if op == 'not_a_file':
        return {'nothing': True}
    return None


async def gui_custom_tab_download(tab, ref, offset, size, context):
    """Байты файла вкладки окнами: `('blob', n)` — n байт `offset % 251`; `('broken', n)` — ломается после первого окна."""
    kind, total = ref
    if kind == 'broken' and offset > 0:
        raise RuntimeError('probe download broke')
    end = min(total, offset + size)
    return bytes(i % 251 for i in range(offset, end))


async def gui_world_view_frames(source, cursor, target, context):
    """Кадры пробника по списку; курсор — индекс последнего отданного кадра. Вперёд — только недостающие, назад — с
    начала (`reset`). Источника нет — `gone`."""
    FRAME_CALLS.append((source, cursor, target))
    frames = SOURCES.get(source)
    if frames is None:
        return {'gone': True}
    target = min(int(target), len(frames) - 1)
    reset = cursor is None or target < cursor
    start = 0 if reset else cursor + 1
    end = min(target, start + FRAMES_PER_ANSWER[0] - 1)
    return {'reset': reset, 'frames': frames[start:end + 1], 'cursor': end if end >= start else cursor,
            'more': end < target}


async def gui_world_view_body(source, token, offset, size, context):
    data = BODIES.get(token)
    return None if data is None else data[offset:offset + size]


def subscribe_palette_items_changed_event_atomic(handler):
    LISTENERS.append(handler)


def unsubscribe_palette_items_changed_event_atomic(handler):
    LISTENERS.remove(handler)


def fire(palette):
    """Тест: набор элементов палитры изменился."""
    for handler in tuple(LISTENERS):
        handler(palette)


async def get_settings_catalog(source):
    if source != 'devices':
        raise ValueError(source)
    return {'first': {'children': {'channels': {'rows': [{'id': 'a.b', 'title': 'First channel'}]}}}}


def subscribe_settings_catalog_changed_event_atomic(handler):
    CATALOG_LISTENERS.append(handler)


def unsubscribe_settings_catalog_changed_event_atomic(handler):
    CATALOG_LISTENERS.remove(handler)


#: Меню записи дерева (тест): (что, запись, пункт или пункты).
FILES_MENU = []


async def gui_files_menu_state(entry, items, context):
    FILES_MENU.append(('state', dict(entry), list(items)))
    return {'items': {item: {'visible': True, 'enabled': entry['kind'] != 'l', 'note': None} for item in items}}


async def gui_files_menu_click(entry, item, context, *, action=None):
    FILES_MENU.append(('click', dict(entry), item))
    if entry['sealed']:
        action.open_custom_tab('counter', {'from_menu': entry['name']})
    return None if item != 'probe_dir' else 'probe refuses folders'


async def gui_files_tree_click(entry, click, context, *, action=None):
    """Щелчок в дереве: запомнить; по запечатанной записи — открыть свою вкладку `counter` с выбранной записью (двойной —
    ещё и `play`); по записи с именем `boom` — поломка; по `ghost` — просьба открыть чужую (несуществующую) вкладку."""
    TREE_CLICKS.append((dict(entry), click, dict(context)))
    if entry['name'] == 'boom':
        raise RuntimeError('probe tree click broke')
    if entry['name'] == 'ghost':
        action.open_custom_tab('nope', None)
    if entry['sealed']:
        action.open_custom_tab('counter', {'recording': entry['name'], 'play': click == 'double'})


FUNCTIONS = (gui_activity_settings_get, gui_activity_setting_get, gui_activity_settings_set, gui_activity_menu_state,
             gui_activity_menu_click, gui_palette_items, gui_palette_targets, gui_palette_drop, gui_probe_viewer_render,
             gui_probe_view_render, gui_custom_tab_call, gui_files_tree_click, gui_files_menu_state, gui_files_menu_click,
             gui_world_view_frames,
             gui_world_view_body, gui_custom_tab_download, get_settings_catalog)


ATOMIC = (subscribe_palette_items_changed_event_atomic, unsubscribe_palette_items_changed_event_atomic,
          subscribe_settings_catalog_changed_event_atomic, unsubscribe_settings_catalog_changed_event_atomic)


def init(ctx):
    from modules.gui_probe.content import gui_probe_content_describe, gui_probe_content_render
    from kernel.modules import FUNCTION_ASYNC
    ctx.kernel_register_public_function_atomic('gui_probe_content_describe', gui_probe_content_describe,
                                               'bounded representation description probe', FUNCTION_ASYNC)
    ctx.kernel_register_public_function_atomic('gui_probe_content_render', gui_probe_content_render,
                                               'bounded stream probe', FUNCTION_ASYNC)
    from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC
    CALLS.clear()
    LISTENERS.clear()
    CATALOG_LISTENERS.clear()
    VIEW_CALLS.clear()
    TAB_CALLS.clear()
    TREE_CLICKS.clear()
    FILES_MENU.clear()
    SOURCES.clear()
    BODIES.clear()
    FRAME_CALLS.clear()
    FRAMES_PER_ANSWER[0] = 16
    _MODEL.clear()
    _VERSIONS.clear()
    _CLOCK[0] = 0
    _model_set('value', 0)
    _CTX[0] = ctx
    SLOW.clear()
    _NAMES.clear()
    for function in FUNCTIONS:
        ctx.kernel_register_public_function_atomic(function.__name__, function, 'пробник', FUNCTION_ASYNC)
        _NAMES.append(function.__name__)
    for function in ATOMIC:
        ctx.kernel_register_public_function_atomic(function.__name__, function, 'пробник', FUNCTION_ATOMIC)
        _NAMES.append(function.__name__)
    return None


def unload(ctx):
    for name in reversed(_NAMES):
        ctx.kernel_unregister_public_function_atomic(name)
    _NAMES.clear()
    return None


def get_i_state(ctx, capture, tool_activities):
    return {'v': _CLOCK[0], 'model': dict(_MODEL)}


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    last = prev_p_list[-1] if prev_p_list else prev_i
    if last is None or last['v'] == _CLOCK[0]:
        return None
    return {'v': _CLOCK[0], 'set': {key: _MODEL[key] for key, version in _VERSIONS.items() if version > last['v']}}


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    return None
