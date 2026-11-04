# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Просмотр записи окнами gui (ТЗ `TZ_module_recorder` §4; договор gui «мир модуля в окне» от 30.10, согласован
владельцем).

Все вызовы — от gui: вкладка отвечает ключом `world_view` (окну, откуда пришёл вызов; источник — имя записи, надпись
плашки и кнопки — наши), кадры и тела gui тянет сам (`gui_world_view_frames`, `gui_world_view_body`). Окно — пара
`(gui, session)` контекста. Позиция в ответе `world_view` —
`{'at': позиция в индексе, 'epoch': поколение записи}`: обрезка будущего сдвигает поколение, и окна этой записи на
следующем запросе получают `gone`. Удалённая запись — тоже `gone`. Обратного вызова в gui нет (решение владельца)."""
import collections

from modules.recorder import model, recording, state, storage

Watch = collections.namedtuple('Watch', 'recording position epoch')


class PlaybackError(ValueError):
    """Отказ действия просмотра по вине вызвавшего — текст окну."""


def window_of(context):
    if not isinstance(context, dict):
        raise PlaybackError('контекст вызова — словарь gui')
    gui, session = context.get('gui'), context.get('session')
    if not isinstance(gui, str) or not isinstance(session, str):
        raise PlaybackError('в контексте нет окна (gui, session)')
    return gui, session


def index_of(name):
    if not isinstance(name, str):
        return None
    found, index = state.INDEXES.try_get(name)
    if not found or index.deleted:
        return None
    return index


def key_of(window):
    """Ключ окна в модели вкладки: `gui/session`."""
    return f'{window[0]}/{window[1]}'


def publish():
    """Модель вкладки: какое окно что смотрит — `{ключ окна: {recording, at}}`. Вкладка окна узнаёт свой ключ вызовом
    `whoami` и по модели видит, что окно вышло из записи само (плашка gui «К живому миру», `gone`)."""
    model.set_values(**{model.WATCHING: {key_of(window): {'recording': watch.recording, 'at': watch.position}
                                         for window, watch in state.WINDOWS.snapshot()}})


def watch(window, value):
    state.WINDOWS.set(window, value)
    publish()


def forget(window):
    removed, _ = state.WINDOWS.try_remove(window)
    if removed:
        publish()


def forget_recording(name):
    """Забыть окна записи (удалена или обрезана): их следующий запрос кадров и так получит `gone`."""
    for window, watched in state.WINDOWS.snapshot():
        if watched.recording == name:
            state.WINDOWS.try_remove(window)
    publish()


def watchers(name):
    return [window for window, watch in state.WINDOWS.snapshot() if watch.recording == name]


BUTTON = {'ru': 'К живому миру', 'en': 'To the live world'}


def banner(name, time, position, count):
    """Надпись плашки окна (решение архитектора 30.10): запись, дата и время кадра, «кадр N из M»."""
    moment = f'{time[6:8]}.{time[4:6]}.{time[0:4]} {time[9:11]}:{time[11:13]}:{time[13:15]}'
    return {'ru': f'Сейчас отображается: запись {name} · {moment} · кадр {position + 1} из {count}',
            'en': f'Now showing: recording {name} · {moment} · frame {position + 1} of {count}'}


# --- ответы вкладки -----------------------------------------------------------------------------------------------

async def answer(index, position, window):
    """Ответ вкладке. `interface` — справка для фронтенда: есть ли в мире этого кадра хоть одна GUI-активность — окну
    есть куда сесть после «Вернуться сюда» (gui пересаживает окно и на запись другого запуска; решение владельца
    04.11). Без неё «Вернуться сюда» бекенд не запрещает — система без gui законна; кнопку отсеивает фронтенд вкладки,
    чтобы окно не потеряло управление."""
    entries = index.snapshot()
    entry = entries[position]
    frame = entry.value(position)
    frame['count'] = len(entries)
    return {'world_view': {'source': index.name, 'position': {'at': position, 'epoch': index.epoch},
                           'banner': banner(index.name, entry.time, position, len(entries)), 'button': BUTTON},
            'frame': frame,
            'interface': {'exists': await storage.interface_exists(index, position)}}


async def _show(window, index, position):
    count = index.count()
    if count == 0:
        raise PlaybackError(f'в записи {index.name} нет кадров')
    position = max(0, min(count - 1, position))
    watch(window, Watch(index.name, position, index.epoch))
    return await answer(index, position, window)


async def open_recording(context, name, position=None):
    """Войти в просмотр: идущая запись останавливается (решение архитектора); по умолчанию — последний кадр."""
    window = window_of(context)
    index = index_of(name)
    if index is None:
        raise PlaybackError(f'записи {name!r} нет')
    if state.RECORDING.get() is not None:
        await recording.stop()
    target = index.count() - 1 if position is None else _int(position, 'position')
    return await _show(window, index, target)


def current(context):
    window = window_of(context)
    found, watch = state.WINDOWS.try_get(window)
    if not found:
        raise PlaybackError('окно не смотрит запись')
    index = index_of(watch.recording)
    if index is None or index.epoch != watch.epoch:
        forget(window)
        raise PlaybackError('записи больше нет или её будущее стёрто')
    return window, watch, index


async def seek(context, position=None, time=None):
    window, _, index = current(context)
    if time is not None:
        if not isinstance(time, str):
            raise PlaybackError('time — текст вида ГГГГММДД_ЧЧММСС_ммм')
        target = index.nearest(time)
    else:
        target = _int(position, 'position')
    return await _show(window, index, target)


async def step(context, delta):
    window, watch, index = current(context)
    return await _show(window, index, watch.position + _int(delta, 'delta'))


def close(context):
    forget(window_of(context))
    return {'world_view': None}


def _int(value, name):
    if type(value) is not int:
        raise PlaybackError(f'{name} — целое число, получено {value!r}')
    return value


# --- gui тянет кадры и тела ---------------------------------------------------------------------------------------

GONE = {'gone': True}


def _position(value):
    if isinstance(value, dict) and type(value.get('at')) is int and type(value.get('epoch')) is int:
        return value['at'], value['epoch']
    return None


async def frames(name, cursor, target, context):
    """→ `{'reset', 'frames', 'cursor', 'more'}` или `{'gone': True}` (протокол gui §5г)."""
    index = index_of(name)
    aim = _position(target)
    if index is None or aim is None or aim[1] != index.epoch:
        return GONE
    have = _position(cursor)
    if have is not None and have[1] != index.epoch:
        return GONE
    entries = index.snapshot()
    if not entries:
        return GONE
    goal = max(0, min(len(entries) - 1, aim[0]))
    if have is not None and have[0] == goal:
        return {'reset': False, 'frames': [], 'cursor': cursor, 'more': False}
    start = index.group(goal)
    if start is None:
        return GONE
    if have is not None and have[0] < goal and index.group(have[0]) == start:
        reset, first = False, have[0] + 1
        previous = entries[have[0]].number
    else:
        reset, first = True, start
        previous = None
    limit = state.SETTINGS.playback.max_response_bytes
    out, size, last = [], 0, None
    for position in range(first, goal + 1):
        entry = entries[position]
        piece = []
        if previous is not None and entry.kind == 'P':
            piece.extend([storage.EMPTY_MAGIC] * (entry.number - previous - 1))
        piece.append(await storage.frame_bytes(index, entry))
        weight = sum(len(item) for item in piece)
        if out and size + weight > limit:
            break
        out.extend(piece)
        size += weight
        last = position
        previous = entry.number
    return {'reset': reset, 'frames': out, 'cursor': {'at': last, 'epoch': index.epoch}, 'more': last < goal}


async def body(name, token, offset, size, context):
    """Окно тела записи по знаку; нет тела или записи — `None`."""
    if not storage.valid_token(token):
        raise ValueError(f'знак тела — латиница, цифры, «_» и «-», получено {token!r}')
    if type(offset) is not int or offset < 0 or type(size) is not int or size < 0:
        raise ValueError(f'offset и size — целые ≥ 0, получено {offset!r}, {size!r}')
    index = index_of(name)
    if index is None:
        return None
    return await storage.body_window(index, token, offset, min(size, state.SETTINGS.playback.max_body_window_bytes))
