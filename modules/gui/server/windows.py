# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Окна браузера и модули: события вкладок и окна, воспроизведение записи модуля в окне (решения владельца 30.10).

Все вызовы идут от gui к модулю (решение «без обратного вызова»): функций «gui, сделай» у gui нет, модуль отвечает на
вызовы gui, gui применяет ответ.

**События** — через функцию вкладки модуля `gui_custom_tab_call(tab, op, args, context, *, action)`, служебными `op`
с префиксом `gui.` (своих таких модуль не заводит, окно их не шлёт):
- `gui.opened` / `gui.closed` / `gui.shown` / `gui.hidden` — вкладка модуля в окне (намерение окна
  `custom_tab_event`);
- `gui.window_gone` — окна больше нет: оно сказало «пока» при закрытии страницы (намерение `bye`) или его потока нет
  дольше `[stream].window_gone_s`. Получают модули, которых окно касается: их вкладка в нём открывалась или они
  включали в нём воспроизведение;
- `gui.playback_ended {recording, reason}` — окно вышло из записи модуля не по его ответу: `user` (кнопка «К живому
  миру»), `window_gone`, `gone` (модуль ответил, что записи нет), `replaced` (другой модуль включил свою),
  `out_of_zone`.
Падение модуля на событии — WARNING `gui.custom_tab_call_failed`; окну ответ не нужен.

**Воспроизведение.**
- Включить, сменить момент, выключить — ключ `playback` в ответе `gui_custom_tab_call` (`{recording, position,
  title}` или `None`); применяется к окну, откуда пришёл вызов. Окну — личное уведомление `playback` (и поле `playback`
  в `hello` переподключённого окна).
- Кадры окно тянет у gui (намерение `playback_frames`), gui — у модуля-владельца:
  `gui_playback_frames(recording, cursor, target, context) → {reset, frames, cursor, more} | {gone: True}`. Курсор
  держит gui: окно говорит только `fresh` — «мир у меня не из этой записи, начни заново».
- Тела записи — `GET /api/playback/body/<знак>` → `gui_playback_body(recording, token, offset, size, context)`.
- **Зона (первая версия):** окно GUI видит только свою комнату и вложенные, а запись — весь мир. Воспроизведение —
  только у GUI главной комнаты мира; иначе ответ модуля не применяется, модулю — `gui.playback_ended` с
  `out_of_zone`. Фильтр кадров по комнатам — позже, решением архитектора.
"""
import dataclasses

from kernel.notifications import SEVERITY_WARNING
from sync.collections_concurrent import ConcurrentDict, ConcurrentQueue

from modules.gui import state
from modules.gui.server import auth, channel
from modules.gui.server.commands import FUNCTION, Refused
from modules.gui.server.live import BINARY, WINDOW, body_content_type

CALL = 'gui_custom_tab_call'
FRAMES = 'gui_playback_frames'
BODY = 'gui_playback_body'
BODY_PREFIX = '/api/playback/body/'
TAB_EVENTS = ('opened', 'closed', 'shown', 'hidden')
RESERVED = 'gui.'
NOTICE = 'playback'


@dataclasses.dataclass
class Playback:
    module: str
    tab: str
    recording: object
    position: object
    title: object
    cursor: object = None

    def notice(self):
        return {'module': self.module, 'recording': self.recording, 'position': self.position, 'title': self.title,
                'check_s': state.SETTINGS.playback.check_s}


class Windows:
    def __init__(self, ctx, server, contracts):
        self._ctx = ctx
        self._server = server
        self._contracts = contracts
        #: Окно → модули, которых оно касается: `{модуль: имя вкладки}` (событие идёт через вкладку модуля).
        self._touched = ConcurrentDict(name='gui-window-modules')
        #: Окно → `Playback`.
        self._playback = ConcurrentDict(name='gui-window-playback')
        #: Окно без потока → с какого момента (часы — срок внешней среды).
        self._orphans = ConcurrentDict(name='gui-window-orphans')
        #: Окно → номер последнего выданного билета: билет берёт каждый вызов вкладки до ответа модуля и каждый выход из
        #: записи. Ответы модулей приходят в порядке готовности, а не в порядке вызовов: `playback` из ответа
        #: применяется, только если его билет новее последнего применённого (`_applied`). Так поздний ответ «перемотать»
        #: не вернёт окно в запись после «К живому миру», а из двух перемоток побеждает последняя вызванная.
        #: Ушедшее окно билеты не теряет (поздний ответ ему — устаревший).
        self._tickets = ConcurrentDict(name='gui-window-tickets')
        self._applied = ConcurrentDict(name='gui-window-applied')
        #: (окно, модуль, вкладка) → номер последнего принятого события вкладки (`seq` окна): команды окна идут
        #: отдельными запросами и могут обогнать друг друга — старое событие отбрасывается.
        self._event_seq = ConcurrentDict(name='gui-window-event-seq')
        #: (окно, модуль) → очередь событий модулю и признак «её разбирает задача»: события одного окна одному модулю
        #: доходят по одному и в том порядке, в каком gui их принял (отдельная задача на событие — в любом порядке).
        self._event_queues = ConcurrentDict(name='gui-window-event-queues')
        self._event_pumps = ConcurrentDict(name='gui-window-event-pumps')

    def register(self, commands, routes):
        for name, handler in (('custom_tab_event', self.tab_event), ('bye', self.bye),
                              ('playback_frames', self.frames), ('playback_leave', self.leave)):
            commands.add(name, FUNCTION, handler)
        routes.api_prefixes.append(('GET', BODY_PREFIX, self.body))

    # --- кто и откуда ---

    def _now(self):
        # Срок внешней среды (окно браузера): настоящие часы законны (навык `modules` §11а).
        return self._ctx.kernel_get_act_atomic(auth.CLOCK_ACT).run().value

    def _context(self, session_id, language=None):
        """`context` функций договора для окна (как `Contracts.context`, но без команды: события такта)."""
        found, session = self._server.broadcaster.sessions.try_get(session_id)
        settings = state.SETTINGS
        return {'gui': self._server.activity_id.value, 'user': session.user if found else None, 'session': session_id,
                'language': language, 'frontend': 'web',
                'operator': {'allow_meta_edit': settings.operator.allow_meta_edit}}

    def touch(self, session_id, module, tab):
        self._touched.add_or_update(session_id, {module: tab}, lambda have: have if module in have else
                                    dict(have, **{module: tab}))

    def _tab_of(self, session_id, module):
        found, have = self._touched.try_get(session_id)
        return have.get(module) if found else None

    # --- события модулю ---

    async def _event(self, module, tab, op, args, context):
        try:
            await self._contracts.call(module, CALL, tab, op, args, context)
        except Refused as refusal:
            if refusal.reason == 'failed':
                self._ctx.kernel_notify_atomic(SEVERITY_WARNING, 'gui.custom_tab_call_failed',
                                               {'module': module, 'tab': tab, 'op': op})
            # нет функции — модулю событие не нужно

    def _spawn_event(self, module, tab, op, args, context):
        """Событие модулю — в очередь (окно, модуль); разбирает её одна задача, по порядку."""
        key = (context.get('session'), module)
        self._event_queues.get_or_add(key, lambda: ConcurrentQueue(name=f'gui-tab-events:{module}')).enqueue(
            (tab, op, args, context))
        if self._event_pumps.try_add(key, True):
            self._server.spawn(self._pump(key), f'gui-tab-events:{module}')

    async def _pump(self, key):
        queue = self._event_queues.get_or_add(key, lambda: ConcurrentQueue(name=f'gui-tab-events:{key[1]}'))
        while True:
            found, item = queue.try_dequeue()
            if found:
                tab, op, args, context = item
                await self._event(key[1], tab, op, args, context)
                continue
            # Очередь пуста — снять признак; событие могло лечь между проверкой и снятием: тогда разбирать дальше,
            # если признак удалось взять снова (иначе его взял `_spawn_event` и запустил свою задачу).
            self._event_pumps.try_remove(key)
            if queue.size() == 0 or not self._event_pumps.try_add(key, True):
                return

    async def tab_event(self, args, command):
        """Окно: вкладку модуля открыли, закрыли, показали, спрятали → модулю `gui.<событие>`."""
        found = state.CONTRIBUTIONS
        tab = found.custom_tab(args.get('module'), args.get('tab')) if found is not None else None
        if tab is None:
            raise Refused('no_tab')
        event = args.get('event')
        if event not in TAB_EVENTS:
            raise Refused('bad_command', f'event — одно из {list(TAB_EVENTS)}')
        seq = args.get('seq')
        if isinstance(seq, int) and not isinstance(seq, bool):
            key = (command.session.id, tab.module, tab.name)
            found, previous = self._event_seq.update_or_remove(
                key, lambda has, was: (True, seq if not has or was < seq else was))
            if found and previous >= seq:
                return {}                               # обогнано более поздним событием этой вкладки — устарело
        self.touch(command.session.id, tab.module, tab.name)
        self._spawn_event(tab.module, tab.name, RESERVED + event, None, self._contracts.context(command))
        return {}

    async def bye(self, args, command):
        """Окно закрывает страницу — ушло сразу, не дожидаясь срока."""
        self._gone(command.session.id, command.language)
        return {}

    def tick(self):
        """Такт трансляции: окна без потока дольше `[stream].window_gone_s` — ушли."""
        if self._touched.size() == 0 and self._playback.size() == 0 and self._orphans.size() == 0:
            return
        sessions = self._server.broadcaster.sessions
        ids = {key for key, _ in self._touched.snapshot()} | {key for key, _ in self._playback.snapshot()}
        now = None
        for session_id in ids:
            found, session = sessions.try_get(session_id)
            if found and session.outbox is not None:
                self._orphans.try_remove(session_id)
                continue
            now = self._now() if now is None else now
            seen, since = self._orphans.try_get(session_id)
            if not seen:
                self._orphans.set(session_id, now)
            elif now - since >= state.SETTINGS.stream.window_gone_s:
                self._gone(session_id, None)

    def _gone(self, session_id, language):
        """Окно ушло: владельцу записи — `gui.playback_ended` (`window_gone`), всем модулям окна — `gui.window_gone`."""
        context = self._context(session_id, language)
        self._claim(session_id, self.ticket(session_id))    # поздние ответы ушедшему окну — устаревшие
        _, entry = self._playback.try_remove(session_id)     # снять и взять — одной операцией: между ними не вклиниться
        _, touched = self._touched.try_remove(session_id)
        self._orphans.try_remove(session_id)
        modules = dict(touched or {})
        if entry is not None:
            self._spawn_event(entry.module, entry.tab, RESERVED + 'playback_ended',
                              {'recording': entry.recording, 'reason': 'window_gone'}, context)
            modules.setdefault(entry.module, entry.tab)
        for module, tab in modules.items():
            self._spawn_event(module, tab, RESERVED + 'window_gone', None, context)

    # --- воспроизведение ---

    def playback_of(self, session_id):
        """Для `hello` переподключённого окна: что оно сейчас показывает (`None` — живой мир)."""
        found, entry = self._playback.try_get(session_id)
        return entry.notice() if found else None

    def in_zone(self):
        """Первая версия: воспроизведение — только у GUI главной комнаты мира (её зона — весь мир)."""
        return self._server.room_id == self._ctx.kernel_get_main_room_atomic()

    def ticket(self, session_id):
        """Новый билет окна (растущее целое) — до вызова модуля, ответ которого может нести `playback`."""
        found, previous = self._tickets.add(session_id, 1)
        return (previous if found else 0) + 1

    def _claim(self, session_id, ticket):
        """Поставить билет последним применённым, если он новее, → удалось ли (одной операцией под замком словаря)."""
        found, previous = self._applied.update_or_remove(
            session_id, lambda has, was: (True, ticket if not has or was < ticket else was))
        return not found or previous < ticket

    def resend_playback(self, session):
        """Подключение потока окна: что оно сейчас показывает — запись или живой мир (`None`). Личное уведомление,
        отправленное, пока потока не было, не доходит; состояние повторяется."""
        self._send(session, self.playback_of(session.id))

    def _send(self, session, value):
        self._server.broadcaster.send_personal(session, channel.notice(None, NOTICE, value))

    def apply_answer(self, module, tab, value, command, ticket):
        """Ответ `gui_custom_tab_call` с ключом `playback` — окну, откуда пришёл вызов; `ticket` — билет, взятый до
        вызова (`ticket()`). Устаревший ответ (после него окно уже меняли) не применяется: модуль своё уже узнал —
        `gui.playback_ended` при выходе или ответ на более поздний вызов."""
        if not isinstance(value, dict) or 'playback' not in value:
            return
        spec, session = value['playback'], command.session
        if not self._claim(session.id, ticket):
            return
        context = self._contracts.context(command)
        found, was = self._playback.try_get(session.id)
        if spec is None:
            if found and was.module == module:
                self._playback.try_remove(session.id)
                self._send(session, None)
            return
        if not isinstance(spec, dict) or 'recording' not in spec:
            raise Refused('failed', 'playback — {recording, position, title} или None')
        recording = spec['recording']
        if not self.in_zone():
            self._spawn_event(module, tab, RESERVED + 'playback_ended',
                              {'recording': recording, 'reason': 'out_of_zone'}, context)
            return
        if found and was.module != module:
            self._spawn_event(was.module, was.tab, RESERVED + 'playback_ended',
                              {'recording': was.recording, 'reason': 'replaced'}, context)
        same = found and was.module == module and was.recording == recording
        entry = Playback(module, tab, recording, spec.get('position'), spec.get('title'),
                         was.cursor if same else None)
        self._playback.set(session.id, entry)
        self.touch(session.id, module, tab)
        self._send(session, entry.notice())

    def _entry(self, command):
        found, entry = self._playback.try_get(command.session.id)
        if not found:
            raise Refused('no_playback')
        return entry

    def _end(self, session, entry, reason, context):
        """Окно выходит из записи не по ответу модуля: окну — живой мир, модулю — `gui.playback_ended`."""
        # Снять, только если окно всё ещё показывает именно эту запись — одной операцией под замком словаря (между
        # проверкой и снятием другая задача могла сменить запись). Окно уже показывает другое (модуль сменил запись,
        # другой модуль включил свою, окно вышло) — выход устаревший: ответ на запрос кадров старой записи пришёл позже
        # смены; прежний владелец своё `playback_ended` уже получил при смене, окно не трогать.
        found, now = self._playback.update_or_remove(session.id, lambda has, was: (has and was is not entry, was))
        if not (found and now is entry):
            return
        self._claim(session.id, self.ticket(session.id))   # ответы на вызовы, начатые до выхода, — устаревшие
        self._send(session, None)
        self._spawn_event(entry.module, entry.tab, RESERVED + 'playback_ended',
                          {'recording': entry.recording, 'reason': reason}, context)

    async def frames(self, args, command):
        """Окно тянет кадры записи до текущей позиции. `fresh` — мир окна не из этой записи: курсор заново."""
        entry = self._entry(command)
        context = self._contracts.context(command)
        cursor = None if args.get('fresh') else entry.cursor
        try:
            value = await self._contracts.call(entry.module, FRAMES, entry.recording, cursor, entry.position, context)
        except Refused as refusal:
            if refusal.reason == 'no_function':
                self._end(command.session, entry, 'gone', context)
            raise
        if isinstance(value, dict) and value.get('gone'):
            self._end(command.session, entry, 'gone', context)
            return {'gone': True}
        if not isinstance(value, dict) or not isinstance(value.get('frames'), (list, tuple)):
            raise Refused('failed', 'gui_playback_frames: ждали {reset, frames, cursor, more} или {gone: True}')
        frames = [bytes(item) for item in value['frames']]
        if sum(len(item) for item in frames) > state.SETTINGS.playback.frames_max:
            raise Refused('failed', f'кадров больше потолка [playback].frames_max ({state.SETTINGS.playback.frames_max} Б)')
        found, now = self._playback.try_get(command.session.id)
        if found and now is entry:
            entry.cursor = value.get('cursor')
        return {'reset': bool(value.get('reset')), 'frames': frames, 'more': bool(value.get('more')),
                'position': entry.position}

    async def leave(self, args, command):
        """Кнопка «К живому миру»."""
        found, entry = self._playback.try_get(command.session.id)
        if found:
            self._end(command.session, entry, 'user', self._contracts.context(command))
        return {}

    async def body(self, request, user, body):
        """Тело чанка записи по знаку — у модуля-владельца, окнами чтения."""
        token = request.path[len(BODY_PREFIX):]
        found, session = self._server.broadcaster.sessions.try_get(request.headers.get('x-session', ''))
        entry = self._playback.try_get(session.id)[1] if found else None
        if entry is None or not token:
            return await self._missing(request)
        context = self._context(session.id)
        hint = request.query.get('hint')
        headers = {'content-type': BINARY if request.query.get('download') == '1' else body_content_type(hint),
                   'cache-control': 'no-store', 'x-content-type-options': 'nosniff',
                   'content-security-policy': 'sandbox'}
        offset, status = 0, 200
        while True:
            try:
                data = await self._contracts.call(entry.module, BODY, entry.recording, token, offset, WINDOW, context)
            except Refused:
                data = None
            if data is None and offset == 0:
                return await self._missing(request)
            data = bytes(data or b'')
            offset += len(data)
            last = len(data) < WINDOW
            request.started = True
            await self._server.transport_send(request.session, status, headers if status else None, data, not last)
            if last:
                return
            status = None

    async def _missing(self, request):
        request.started = True
        await self._server.transport_send(request.session, 404, {'content-type': 'text/plain; charset=utf-8'},
                                          b'not available', False)
