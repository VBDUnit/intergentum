# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Окна браузера и модули: события вкладок и окна, подмена мира окна модулем (решения владельца 30.10).

Все вызовы идут от gui к модулю (решение «без обратного вызова»): функций «gui, сделай» у gui нет, модуль отвечает на
вызовы gui, gui применяет ответ.

**События** — через функцию вкладки модуля `gui_custom_tab_call(tab, op, args, context, *, action)`, служебными `op`
с префиксом `gui.` (своих таких модуль не заводит, окно их не шлёт):
- `gui.opened` / `gui.closed` / `gui.shown` / `gui.hidden` — вкладка модуля в окне (намерение окна
  `custom_tab_event`);
- `gui.window_gone` — окна больше нет: оно сказало «пока» при закрытии страницы (намерение `bye`) или его потока нет
  дольше `[stream].window_gone_s`. Получают модули, которых окно касается: их вкладка в нём открывалась или они
  подменяли в нём мир;
- `gui.world_view_ended {source, reason}` — окно вернулось к живому миру не по ответу модуля: `user` (кнопка на
  плашке), `window_gone`, `gone` (модуль ответил, что источника нет), `replaced` (другой модуль подменил мир своим),
  `out_of_zone`.
Падение модуля на событии — WARNING `gui.custom_tab_call_failed`; окну ответ не нужен.

**Подмена мира окна.** gui не знает, откуда у модуля кадры и что они значат: это кадры мира, которые окно показывает
вместо живого, и два текста модуля — для плашки и для кнопки возврата.
- Включить, сдвинуть, выключить — ключ `world_view` в ответе `gui_custom_tab_call` (`{source, position, banner,
  button}` или `None`); применяется к окну, откуда пришёл вызов. Окну — личное уведомление `world_view` (и поле
  `world_view` в `hello` переподключённого окна).
- Кадры окно тянет у gui (намерение `world_view_frames`), gui — у модуля-владельца:
  `gui_world_view_frames(source, cursor, target, context) → {reset, frames, cursor, more} | {gone: True}`. Курсор
  держит gui: окно говорит только `fresh` — «мир у меня не из этого источника, начни заново».
- Тела бинарных чанков — `GET /api/world_view/body/<знак>` → `gui_world_view_body(source, token, offset, size,
  context)`.
- **Зона (первая версия):** окно GUI видит только свою комнату и вложенные, а кадры модуля — весь мир. Подмена —
  только у GUI главной комнаты мира; иначе ответ модуля не применяется, модулю — `gui.world_view_ended` с
  `out_of_zone`. Фильтр кадров по комнатам — позже, решением архитектора.
"""
import dataclasses

from kernel.modules import FUNCTION_NON_ATOMIC
from kernel.modules.errors import ModuleNotLoadedError, ModuleUnloadingError, PublicFunctionNotFoundError
from kernel.notifications import SEVERITY_WARNING
from sync.collections_concurrent import ConcurrentDict, ConcurrentQueue
from sync.threads import run_blocking

from modules.gui import state
from modules.gui.server import auth, channel
from modules.gui.server.commands import FUNCTION, Refused
from modules.gui.server.live import BINARY, WINDOW, body_content_type

CALL = 'gui_custom_tab_call'
FRAMES = 'gui_world_view_frames'
#: Читатель формата I/P одинаков для кадров любого поставщика.
POSITION_READER = 'recorder'
PREPARE_POSITION = 'recorder_prepare_position_frames'
BODY = 'gui_world_view_body'
BODY_PREFIX = '/api/world_view/body/'
TAB_EVENTS = ('opened', 'closed', 'shown', 'hidden')
RESERVED = 'gui.'
NOTICE = 'world_view'
ENDED = RESERVED + 'world_view_ended'


@dataclasses.dataclass(frozen=True)
class WorldView:
    """Окно показывает мир модуля: `source` и `position` — значения модуля (gui их не разбирает), `banner` и `button` —
    его тексты плашки и кнопки возврата (строка или банк языков)."""
    module: str
    tab: str
    source: object
    position: object
    banner: object
    button: object
    cursor: object = None
    revision: int = 0
    intent: int = 0
    complete: bool = False
    shown: bool = False
    history: dict | None = None
    archive_frames: tuple = ()

    def notice(self):
        return {'module': self.module, 'source': self.source, 'position': self.position, 'banner': self.banner,
                'button': self.button, 'check_s': state.SETTINGS.world_view.check_s,
                'revision': self.revision, 'intent': self.intent}


@dataclasses.dataclass(frozen=True)
class WindowControl:
    ticket: int = 0
    applied: int = 0
    intent: int = 0
    view: object = None


class Windows:
    def __init__(self, ctx, server, contracts):
        self._ctx = ctx
        self._server = server
        self._contracts = contracts
        #: Окно → модули, которых оно касается: `{модуль: имя вкладки}` (событие идёт через вкладку модуля).
        self._touched = ConcurrentDict(name='gui-window-modules')
        #: Окно → неизменяемый WindowControl: билет, намерение и WorldView меняются вместе.
        self._controls = ConcurrentDict(name='gui-window-control')
        #: Окно без потока → с какого момента (часы — срок внешней среды).
        self._orphans = ConcurrentDict(name='gui-window-orphans')
        #: Окно → номер последнего выданного билета: билет берёт каждый вызов вкладки до ответа модуля и каждый выход из
        #: подмены мира. Ответы модулей приходят в порядке готовности, а не в порядке вызовов: `world_view` из ответа
        #: применяется, только если его билет новее последнего применённого и намерение актуально. Поздний «сдвинь» не
        #: вернёт окно в подмену после кнопки возврата, а из двух сдвигов побеждает последний вызванный.
        #: Ушедшее окно билеты не теряет (поздний ответ ему — устаревший).
        #: (окно, модуль, вкладка) → номер последнего принятого события вкладки (`seq` окна): команды окна идут
        #: отдельными запросами и могут обогнать друг друга — старое событие отбрасывается.
        self._event_seq = ConcurrentDict(name='gui-window-event-seq')
        #: (окно, модуль) → очередь событий модулю и признак «её разбирает задача»: события одного окна одному модулю
        #: доходят по одному и в том порядке, в каком gui их принял (отдельная задача на событие — в любом порядке).
        self._event_queues = ConcurrentDict(name='gui-window-event-queues')
        self._event_pumps = ConcurrentDict(name='gui-window-event-pumps')

    def register(self, commands, routes):
        for name, handler in (('custom_tab_event', self.tab_event), ('bye', self.bye),
                              ('world_view_frames', self.frames), ('world_view_leave', self.leave),
                              ('world_view_shown', self.shown)):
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
        if self._touched.size() == 0 and self._controls.size() == 0 and self._orphans.size() == 0:
            return
        sessions = self._server.broadcaster.sessions
        ids = {key for key, _ in self._touched.snapshot()} | {key for key, control in self._controls.snapshot() if control.view is not None}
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
        """Окно ушло: модулю, чей мир оно показывало, — `gui.world_view_ended` (`window_gone`), всем модулям окна —
        `gui.window_gone`."""
        context = self._context(session_id, language)
        previous = self._update(session_id, lambda c: dataclasses.replace(c, ticket=c.ticket + 1,
                                applied=c.ticket + 1, view=None))
        entry = previous.view
        _, touched = self._touched.try_remove(session_id)
        self._orphans.try_remove(session_id)
        modules = dict(touched or {})
        if entry is not None:
            self._spawn_event(entry.module, entry.tab, ENDED, {'source': entry.source, 'reason': 'window_gone'}, context)
            modules.setdefault(entry.module, entry.tab)
        for module, tab in modules.items():
            self._spawn_event(module, tab, RESERVED + 'window_gone', None, context)

    # --- подмена мира окна ---

    def view_of(self, session_id):
        """Для `hello` переподключённого окна: что оно сейчас показывает (`None` — живой мир)."""
        control = self._control(session_id)
        return control.view.notice() if control.view is not None else {'revision': control.applied, 'intent': control.intent}

    def in_zone(self):
        """Первая версия: подмена мира — только у GUI главной комнаты мира (её зона — весь мир)."""
        return self._server.room_id == self._ctx.kernel_get_main_room_atomic()

    def _control(self, session_id):
        return self._controls.try_get(session_id)[1] or WindowControl()

    def _update(self, session_id, change):
        """Единственная точка линейного изменения билета, намерения, мира и курсора окна."""
        _, previous = self._controls.update_or_remove(session_id,
            lambda has, c: (True, change(c if has else WindowControl())))
        return previous or WindowControl()

    def ticket(self, session_id, intent=None):
        previous = self._update(session_id, lambda c: dataclasses.replace(c, ticket=c.ticket + 1,
            intent=max(c.intent, intent) if intent is not None else c.intent))
        return previous.ticket + 1

    def intent_of(self, session_id):
        return self._control(session_id).intent

    def resend_view(self, session):
        """Подключение потока окна: что оно сейчас показывает — мир модуля или живой (`None`). Личное уведомление,
        отправленное, пока потока не было, не доходит; состояние повторяется."""
        self._send(session, self.view_of(session.id))

    def _send(self, session, value):
        self._server.broadcaster.send_personal(session, channel.notice(None, NOTICE, value))

    def apply_answer(self, module, tab, value, command, ticket, intent=0):
        """Ответ `gui_custom_tab_call` с ключом `world_view` — окну, откуда пришёл вызов; `ticket` — билет, взятый до
        вызова (`ticket()`). Устаревший ответ (после него окно уже меняли) не применяется: модуль своё уже узнал —
        `gui.world_view_ended` при выходе или ответ на более поздний вызов."""
        if not isinstance(value, dict) or 'world_view' not in value:
            return
        spec, session = value['world_view'], command.session
        context = self._contracts.context(command)
        if spec is None:
            previous = self._update(session.id, lambda c: dataclasses.replace(c, applied=ticket, view=None)
                if c.applied < ticket and (not intent or c.intent == intent) and c.view is not None and c.view.module == module else c)
            if previous.applied < ticket and (not intent or previous.intent == intent) and previous.view is not None and previous.view.module == module:
                self._send(session, {'revision': ticket, 'intent': previous.intent})
            return
        if not isinstance(spec, dict) or 'source' not in spec:
            raise Refused('failed', 'world_view — {source, position, banner, button} или None')
        source = spec['source']
        if not self.in_zone():
            self._spawn_event(module, tab, ENDED, {'source': source, 'reason': 'out_of_zone'}, context)
            return
        def change(c):
            if c.applied >= ticket or (intent and c.intent != intent):
                return c
            was = c.view
            same = was is not None and was.module == module and was.source == source
            entry = WorldView(module, tab, source, spec.get('position'), spec.get('banner'), spec.get('button'),
                              was.cursor if same else None, revision=ticket, intent=intent,
                              history=was.history if same else None, archive_frames=was.archive_frames if same else ())
            return dataclasses.replace(c, applied=ticket, view=entry)
        previous = self._update(session.id, change)
        if previous.applied >= ticket or (intent and previous.intent != intent):
            return
        was = previous.view
        if was is not None and was.module != module:
            self._spawn_event(was.module, was.tab, ENDED, {'source': was.source, 'reason': 'replaced'}, context)
        self.touch(session.id, module, tab)
        self._send(session, change(previous).view.notice())

    def _entry(self, command):
        entry = self._control(command.session.id).view
        if entry is None:
            raise Refused('no_world_view')
        return entry

    def _end(self, session, entry, reason, context, expected_intent=None):
        """Окно возвращается к живому миру не по ответу модуля: окну — живой мир, модулю — `gui.world_view_ended`."""
        # Снять, только если окно всё ещё показывает именно этот мир — одной операцией под замком словаря (между
        # проверкой и снятием другая задача могла его сменить). Окно уже показывает другое (модуль сменил источник,
        # другой модуль подменил мир своим, окно вышло) — выход устаревший: ответ на запрос кадров старого источника
        # пришёл позже смены; прежний владелец своё `world_view_ended` уже получил при смене, окно не трогать.
        expected = entry.intent if expected_intent is None else expected_intent
        previous = self._update(session.id, lambda c: dataclasses.replace(c, ticket=c.ticket + 1,
            applied=c.ticket + 1, view=None) if c.view is entry and c.intent == expected else c)
        if previous.view is not entry or previous.intent != expected:
            return
        self._send(session, {'revision': previous.ticket + 1, 'intent': previous.intent})
        self._spawn_event(entry.module, entry.tab, ENDED, {'source': entry.source, 'reason': reason}, context)

    def _prepare_position(self, frame_bytes, previous):
        ctx = self._ctx
        try:
            if ctx.kernel_module_exists_atomic(POSITION_READER) and any(
                    info.name == PREPARE_POSITION and info.function_class == FUNCTION_NON_ATOMIC
                    for info in ctx.kernel_get_module_public_functions_atomic(POSITION_READER)):
                return ctx.kernel_call_module_function_non_atomic(POSITION_READER, PREPARE_POSITION, frame_bytes, previous)
        except (ModuleNotLoadedError, ModuleUnloadingError, PublicFunctionNotFoundError):
            return None
        return None

    async def frames(self, args, command):
        """Окно тянет кадры модуля до текущей позиции. `fresh` — мир окна не из этого источника: курсор заново."""
        entry = self._entry(command)
        if args.get('revision', entry.revision) != entry.revision:
            return {'stale': True, 'revision': entry.revision}
        context = self._contracts.context(command)
        cursor = None if args.get('fresh') else entry.cursor
        try:
            value = await self._contracts.call(entry.module, FRAMES, entry.source, cursor, entry.position, context)
        except Refused as refusal:
            if refusal.reason == 'no_function':
                self._end(command.session, entry, 'gone', context)
            raise
        if isinstance(value, dict) and value.get('gone'):
            self._end(command.session, entry, 'gone', context)
            return {'gone': True}
        if not isinstance(value, dict) or not isinstance(value.get('frames'), (list, tuple)):
            raise Refused('failed', 'gui_world_view_frames: ждали {reset, frames, cursor, more} или {gone: True}')
        frames = [bytes(item) for item in value['frames']]
        limit = state.SETTINGS.world_view.frames_max
        if sum(len(item) for item in frames) > limit:
            raise Refused('failed', f'кадров больше потолка [world_view].frames_max ({limit} Б)')
        reset, more = bool(value.get('reset')), bool(value.get('more'))
        history = None if reset or args.get('fresh') else entry.history
        if frames and (reset or history is not None):
            history = await run_blocking(self._prepare_position, frames, history, sanity=self._server.is_alive)
        chain = () if args.get('fresh') else entry.archive_frames
        if reset:
            chain = tuple(frames)
        elif chain and frames:
            chain += tuple(frames)
        # Курсор — выданные байты, а не подтверждение публикации. Продвигаем только захваченную запись: ответ от
        # старой цели или прошлого открытия того же source не может изменить новый просмотр. Клиент, отбросивший
        # уже выданную порцию, обязан запросить fresh; ready подтверждается отдельной командой shown.
        previous = self._update(command.session.id, lambda c: dataclasses.replace(c,
            view=dataclasses.replace(entry, cursor=value.get('cursor'), complete=not more, history=history, archive_frames=chain,
                                     shown=entry.shown and not (reset or frames or more)))
            if c.view is entry and c.intent == entry.intent else c)
        if previous.view is not entry or previous.intent != entry.intent:
            return {'stale': True, 'revision': entry.revision}
        return {'reset': reset, 'frames': frames, 'more': more,
                'position': entry.position, 'revision': entry.revision}

    async def shown(self, args, command):
        """Подтверждение зеркала: вся цепочка именно этой ревизии опубликована."""
        entry = self._entry(command)
        if args.get('revision') != entry.revision or args.get('intent') != entry.intent or not entry.complete:
            raise Refused('stale_world_view')
        previous = self._update(command.session.id, lambda c: dataclasses.replace(c,
            view=dataclasses.replace(entry, shown=True)) if c.view is entry and c.intent == entry.intent else c)
        if previous.view is not entry or previous.intent != entry.intent:
            raise Refused('stale_world_view')
        return {}

    def shown_view(self, command, proof):
        """Проверенная опубликованная позиция окна для запросов к показанному миру."""
        control = self._control(command.session.id)
        entry = control.view
        if (entry is None or not isinstance(proof, dict) or not entry.shown or not entry.complete
                or control.intent != entry.intent
                or proof.get('revision') != entry.revision or proof.get('intent') != entry.intent):
            raise Refused('stale_world_view')
        return entry

    def shown_context(self, command, proof, module):
        entry = self.shown_view(command, proof)
        if entry.module != module:
            raise Refused('stale_world_view')
        return entry.notice()

    def has_view(self, session_id):
        return self._control(session_id).view is not None

    def require_live_view(self, command):
        """Подтвердить живой мир в сессии окна главной комнаты."""
        if not self.in_zone():
            raise Refused('out_of_zone')
        if self._control(command.session.id).view is not None:
            raise Refused('stale_world_view')

    async def leave(self, args, command):
        """Кнопка возврата к живому миру на плашке."""
        intent = args.get('intent')
        if intent is not None:
            if not isinstance(intent, int) or isinstance(intent, bool) or intent < 0:
                raise Refused('bad_command', 'intent — неотрицательное целое')
            self.ticket(command.session.id, intent)
        control = self._control(command.session.id)
        if intent is not None and intent != control.intent:
            return {}
        entry = control.view
        if entry is not None:
            self._end(command.session, entry, 'user', self._contracts.context(command), control.intent)
        return {}

    def attachment_view(self, session, revision, intent):
        control = self._control(session)
        view = control.view
        if (view is not None and view.shown and view.complete and view.archive_frames
                and view.revision == revision and control.intent == view.intent == intent):
            return view
        return None

    async def attachment_window(self, session, view, token, offset, size):
        """Чтение окна тела у источника подтверждённой позиции."""
        def current():
            found = self.attachment_view(session, view.revision, view.intent)
            return found is not None and found.archive_frames is view.archive_frames

        context = self._context(session)
        data = bytearray()
        try:
            while current():
                length = min(size - len(data), WINDOW)
                part = await self._contracts.call(view.module, BODY, view.source, token,
                                                  offset + len(data), length, context)
                if not current() or not isinstance(part, (bytes, bytearray, memoryview)) or len(part) > length or (length and not part):
                    return None
                data.extend(part)
                if len(data) == size:
                    return bytes(data)
        except Refused:
            return None
        return None

    async def body(self, request, user, body):
        """Тело чанка подменённого мира по знаку — у модуля-владельца, окнами чтения."""
        token = request.path[len(BODY_PREFIX):]
        found, session = self._server.broadcaster.sessions.try_get(request.headers.get('x-session', ''))
        entry = self._control(session.id).view if found else None
        if entry is None or not token:
            return await self._missing(request)
        proof = 'revision' in request.query or 'intent' in request.query
        if proof:
            try:
                revision, intent = int(request.query['revision']), int(request.query['intent'])
            except (ValueError, KeyError):
                return await self._missing(request)
            entry = self.attachment_view(session.id, revision, intent)
            if entry is None:
                return await self._missing(request)
        context = self._context(session.id)
        hint = request.query.get('hint')
        headers = {'content-type': BINARY if request.query.get('download') == '1' else body_content_type(hint),
                   'cache-control': 'no-store', 'x-content-type-options': 'nosniff',
                   'content-security-policy': 'sandbox'}
        offset, status = 0, 200
        while True:
            try:
                data = await self._contracts.call(entry.module, BODY, entry.source, token, offset, WINDOW, context)
                if proof:
                    current = self.attachment_view(session.id, revision, intent)
                    if current is None or current.archive_frames is not entry.archive_frames:
                        if offset:
                            return await self._server.transport_close(request.session)
                        return await self._missing(request)
            except Refused:
                data = None
            if data is None and offset == 0:
                return await self._missing(request)
            data = bytes(data or b'')
            offset += len(data)
            last = not data if proof else len(data) < WINDOW
            request.started = True
            await self._server.transport_send(request.session, status, headers if status else None, data, not last)
            if last:
                return
            status = None

    async def _missing(self, request):
        request.started = True
        await self._server.transport_send(request.session, 404, {'content-type': 'text/plain; charset=utf-8'},
                                          b'not available', False)
