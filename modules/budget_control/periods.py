# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сбросы статей и CSV-слепки (арх §8 `budget_reset` / `budget_snapshot`, справочный блок §3, §7; ТЗ фазы 3 §5.6,
§6.3).

**Сброс** — только вниз и только у комнаты с собственным бюджетом статьи: счёт статьи обнуляется у комнаты и у всего
вложенного, вверх — никогда (инвариант «комната = сумма детей» отменён: суточный сброс вложенной иначе вымывал бы
траты из месячного счёта внешней). **Барьер суверенитета** (по умолчанию): вложенная комната со СВОИМ ключом бюджета
той же статьи — суверен, её счёт трогает только её условие; рекурсия на ней останавливается (и не идёт внутрь).
`reset_through = true` у статьи (или `[reset].default_through`) — насквозь: осознанная генеральная уборка. Сброс одной
статьи не трогает ни одну другую: у каждой величины своя ячейка (производные — тоже).

**Условие сброса** — дерево 042 в ключе `budget.<статья>.reset` (только в паре с бюджетом), вход — словарь времени.
Edge-дисциплина: срабатывание — переход «ложь → истина» между прошлой проверкой и нынешней; первая проверка после
старта только запоминает результат (иначе истинное условие сбросило бы счёт при каждом запуске).

**Слепок** — CSV в `<рабочая папка>/<[snapshots].folder>` актами `fs.*`; строка: время слепка; носитель (id + путь);
провайдер или «all»; вид или единица; значение; время прошлого сброса статьи. Представления — строками с пометкой
`view`. Ротация по `max_files`. CSV — формат для человека во внешнем мире; правило «только 078» его не касается."""
import os

from kernel.entities.activity import RoomActivity
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.notifications import SEVERITY_WARNING
from modules.budget_control import accounting, articles, state
from modules.budget_control.public import api

WORKING_DIR = 'working_dir'
PREFIX = 'budget_snapshot_'


def now(ctx):
    return ctx.kernel_get_coarse_time_atomic().local


def _through(room, article):
    value = articles.option(room, article, '.reset_through')
    return value if isinstance(value, bool) else state.SETTINGS.reset.default_through


def _zero(ctx, carrier, article):
    provider, unit = articles.split(article)
    key = accounting.spent_key(unit, provider)
    found, _ = carrier.meta.try_get(AREA_SEMILOCAL, key)
    if found:
        carrier.meta.set(AREA_SEMILOCAL, key, 0)


def _down(ctx, room, article, through):
    """Обнулить статью у комнаты и её жильцов; вложенная комната со своим бюджетом статьи — граница (если не насквозь),
    иначе — вглубь. Жильцы — `kernel_get_descendants_atomic` (у комнаты — все живые жильцы, вложенная — лист)."""
    _zero(ctx, room, article)
    for resident_id in ctx.kernel_get_descendants_atomic(room.id):
        resident = ctx.kernel_find_activity_atomic(resident_id)
        if resident is None:
            continue
        if isinstance(resident, RoomActivity):
            if not through and article in articles.declared(resident):
                continue                                 # барьер суверенитета: её счёт — её условие
            _down(ctx, resident, article, through)
        else:
            _zero(ctx, resident, article)


def reset(ctx, room, article):
    """Сброс статьи комнаты-держателя → `True`; без собственного бюджета статьи — `False` + WARNING."""
    if article not in articles.declared(room):
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'budget_control.reset_denied',
                                 f'room {room.id.value} has no own budget of {article!r}: nothing to reset')
        return False
    _down(ctx, room, article, _through(room, article))
    room.meta.set(AREA_SEMILOCAL, f'{accounting.RESET_AT}{article}', now(ctx))
    return True


def condition_input(ctx, room, article):
    """Вход дерева условия сброса (арх §11): время и минуты с прошлого сброса статьи."""
    moment = now(ctx)
    found, last = room.meta.try_get(AREA_SEMILOCAL, f'{accounting.RESET_AT}{article}')
    since = (moment - last).total_seconds() / 60 if found and hasattr(last, 'tzinfo') else 10 ** 9
    return {'hour': moment.hour, 'minute': moment.minute, 'second': moment.second, 'day': moment.day,
            'month': moment.month, 'year': moment.year, 'weekday': moment.isoweekday(),
            'minutes_since_reset': since}


def rooms(ctx):
    """Комнаты мира процесса — от главной комнаты вглубь по жильцам."""
    main = ctx.kernel_get_main_room_atomic()
    out, stack = [], [main] if main is not None else []
    while stack:
        room = ctx.kernel_find_activity_atomic(stack.pop())
        if not isinstance(room, RoomActivity):
            continue
        out.append(room)
        for resident_id in ctx.kernel_get_descendants_atomic(room.id):
            resident = ctx.kernel_find_activity_atomic(resident_id)
            if isinstance(resident, RoomActivity):
                stack.append(resident.id)
    return out


async def tick_async(ctx):
    """Одна проверка условий сброса по всем комнатам с условиями (edge: ложь → истина)."""
    for room in rooms(ctx):
        for article in articles.declared(room):
            source = articles.option(room, article, '.reset')
            if not isinstance(source, str) or not source.strip():
                continue
            tree = ctx.kernel_parse_assertion_tree_non_atomic(source, 'yaml', strict=True)
            if tree.issues:
                ctx.kernel_notify_atomic(SEVERITY_WARNING, 'budget_control.config_invalid',
                                         f'reset condition of {article!r} in {room.id.value} is broken: {tree.issues}')
                continue
            value = await tree.check_async(condition_input(ctx, room, article)) is True
            key = (room.id.value, article)
            found, previous = state.LAST_CONDITION.try_get(key)
            state.LAST_CONDITION.set(key, value)
            if found and value and not previous:
                if state.SETTINGS.snapshots.on_reset:
                    await snapshot_async(ctx, room.id)
                reset(ctx, room, article)


# --- слепки ---


def _path_of(ctx, activity):
    cards = [card.activity_id.value for card in getattr(activity, 'lineage', ())]
    return '/'.join(cards + [activity.id.value])


def _rows(ctx, stamp, carrier):
    spent = api.budget_get_spent(carrier.id)
    reset_at = spent['reset_at']
    rows = []
    for provider, units in sorted(spent['providers'].items()):
        for unit, value in sorted(units.items()):
            article = f'{provider}.{unit}'
            rows.append((stamp, carrier.id.value, _path_of(ctx, carrier), provider, unit, value,
                         reset_at.get(article, '')))
    for unit, value in sorted(spent['total'].items()):
        rows.append((stamp, carrier.id.value, _path_of(ctx, carrier), 'all', unit, value, reset_at.get(unit, '')))
    for view in state.SETTINGS.views:
        value = api.budget_get_view_value(carrier.id, view)
        if value is not None:
            rows.append((stamp, carrier.id.value, _path_of(ctx, carrier), 'view', view, value, ''))
    return rows


def _csv(rows):
    def cell(value):
        text = value.isoformat() if hasattr(value, 'isoformat') else str(value)
        return '"' + text.replace('"', '""') + '"' if any(c in text for c in ';"\n') else text
    header = 'snapshot_time;carrier;path;provider;unit;value;last_reset\n'
    return header + ''.join(';'.join(cell(v) for v in row) + '\n' for row in rows)


async def _act(ctx, name, *args):
    return (await ctx.kernel_get_act_atomic(name).run_async(*args)).value


async def snapshot_async(ctx, room_id=None, filepath=None):
    """CSV-слепок поддерева комнаты (None — мир процесса) → путь файла; некуда писать — `''` + WARNING."""
    stamp = now(ctx)
    carriers = []
    for room in rooms(ctx):
        carriers.append(room)
        carriers.extend(a for a in map(ctx.kernel_find_activity_atomic, ctx.kernel_get_descendants_atomic(room.id))
                        if a is not None and not isinstance(a, RoomActivity))
    if room_id is not None:
        inside = {room_id}
        for carrier in carriers:                         # поддерево комнаты: она и всё, что лежит в её комнатах
            if carrier.room_id in inside and isinstance(carrier, RoomActivity):
                inside.add(carrier.id)
        carriers = [c for c in carriers if c.id in inside or c.room_id in inside]
    rows = [row for carrier in carriers for row in _rows(ctx, stamp, carrier)]
    if filepath is None:
        found, base = ctx.kernel_global_try_get_atomic(WORKING_DIR)
        if not found or not base:
            ctx.kernel_notify_atomic(SEVERITY_WARNING, 'budget_control.snapshot_skipped', 'no working folder: no snapshot')
            return ''
        folder = os.path.join(base, state.SETTINGS.snapshots.folder)
        await _act(ctx, 'fs.dir.create_async', folder, True)
        filepath = os.path.join(folder, f'{PREFIX}{stamp:%Y-%m-%d_%H%M%S}.csv')
        await _rotate(ctx, folder)
    await _act(ctx, 'fs.binary.write_async', filepath, _csv(rows).encode('utf-8'))
    state.LAST_SNAPSHOT.set(int(stamp.timestamp()))
    return filepath


async def _rotate(ctx, folder):
    names = sorted(entry.name for entry in await _act(ctx, 'fs.dir.list_async', folder)
                   if not entry.is_dir and entry.name.startswith(PREFIX) and entry.name.endswith('.csv'))
    keep = max(1, state.SETTINGS.snapshots.max_files) - 1
    for name in names[:max(0, len(names) - keep)]:
        await _act(ctx, 'fs.file.delete_async', os.path.join(folder, name))
