# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Просмотр записи окнами gui (ТЗ `TZ_module_recorder` §4; договор gui «мир модуля в окне» от 30.10, согласован
владельцем).

Все вызовы — от gui: вкладка отвечает ключом `world_view` (окну, откуда пришёл вызов; источник — имя записи, надпись
плашки и кнопки — наши), кадры и тела gui тянет сам (`gui_world_view_frames`, `gui_world_view_body`). Окно — пара
`(gui, session)` контекста. Позиция в ответе `world_view` —
`{'at': позиция в индексе, 'epoch': поколение записи}`. После удаления записи окна получают `gone`. Обратного вызова
в gui нет (решение владельца)."""
import collections
from bisect import bisect_right
from datetime import datetime, timedelta
from math import ceil

from modules.recorder import model, recording, state, storage

MILLISECOND = timedelta(milliseconds=1)

Watch = collections.namedtuple('Watch', 'recording position epoch intent run', defaults=(0, None))
Run = collections.namedtuple('Run', 'token origin clock')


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

def _show(window, index, position, intent=0, run=None):
    """Выбрать цель по индексу: кадры GUI запросит отдельно."""
    count = index.count()
    if count == 0:
        raise PlaybackError(f'в записи {index.name} нет кадров')
    position = max(0, min(count - 1, position))
    epoch = index.epoch
    watch(window, Watch(index.name, position, epoch, intent, run))
    _, entry = index.entries.try_get(position)
    frame = entry.value(position)
    frame['count'] = count
    return {'world_view': {'source': index.name, 'position': {'at': position, 'epoch': epoch}, 'continuity': epoch,
                           'banner': banner(index.name, entry.time, position, count), 'button': BUTTON},
            'frame': frame}


async def open_recording(context, name, position=None):
    """Войти в просмотр: идущая запись останавливается (решение архитектора); по умолчанию — последний кадр."""
    window = window_of(context)
    index = index_of(name)
    if index is None:
        raise PlaybackError(f'записи {name!r} нет')
    if state.RECORDING.get() is not None:
        await recording.stop()
    target = index.count() - 1 if position is None else _int(position, 'position')
    return _show(window, index, target, context.get('world_view_intent', 0))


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


def seek(context, position=None, time=None):
    window, _, index = current(context)
    if time is not None:
        if not isinstance(time, str):
            raise PlaybackError('time — текст вида ГГГГММДД_ЧЧММСС_ммм')
        target = index.nearest(time)
    else:
        target = _int(position, 'position')
    return _show(window, index, target, context.get('world_view_intent', 0))


def step(context, delta):
    window, watch, index = current(context)
    return _show(window, index, watch.position + _int(delta, 'delta'), context.get('world_view_intent', 0))


def schedule(index):
    """Метки относительно начала записи. Индекс разделяют окна одного поколения."""
    if index.schedule is None or index.schedule[0] != (index.epoch, index.count()):
        times = []
        first = None
        for entry in index.snapshot():
            try:
                date, clock, milliseconds = entry.time.split('_')
                stamp = datetime.fromisoformat(f'{date}T{clock}.{milliseconds}')
            except ValueError as error:
                raise PlaybackError(f'не удалось прочитать время кадра {entry.name}') from error
            if first is None:
                first = stamp
            times.append(max(times[-1] if times else 0, (stamp - first) // MILLISECOND))
        index.schedule = ((index.epoch, index.count()), times)
    return index.schedule[1]


def _clock():
    return state.CTX.kernel_get_act_atomic('sys.time.monotonic').run().value


def advance(context, token=None):
    window, watched, index = current(context)
    proof = context.get('world_view_shown') or {}
    if (proof.get('source') != index.name or proof.get('intent') != watched.intent or
            proof.get('position') != {'epoch': watched.epoch, 'at': watched.position}):
        raise PlaybackError('кадр ещё не подтверждён')
    times = schedule(index)
    if len(times) < 2:
        raise PlaybackError('для воспроизведения нужны два кадра')
    now = _clock()
    run = watched.run
    if token is None:
        token = state.CTX.kernel_random_bytes_atomic(12).hex()
        if watched.position == len(times) - 1:
            run = Run(token, times[0], None)
            return dict(_show(window, index, 0, watched.intent, run), run=token)
        run = Run(token, times[watched.position], now)
    elif run is None or token != run.token:
        raise PlaybackError('воспроизведение остановлено')
    elif run.clock is None:
        run = run._replace(clock=now)
    if watched.position == len(times) - 1:
        state.WINDOWS.set(window, watched._replace(run=None))
        return {'ended': True}
    due = run.origin + (now - run.clock) * 1000
    position = bisect_right(times, due) - 1
    if position > watched.position:
        return dict(_show(window, index, position, watched.intent, run), run=token)
    state.WINDOWS.set(window, watched._replace(run=run))
    return {'run': token, 'wait_ms': max(1, ceil(times[watched.position + 1] - due))}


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
