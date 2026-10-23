# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Намерения вкладов модулей (ТЗ gui §11.3; `protocol.md` §5): вкладки настроек активности, меню активности, палитры,
рассказы о себе и анонсы.

Значения, состояние пунктов и действия — у модуля-владельца файла: gui зовёт его публичные функции с фиксированными
именами **обязательной процедурой на месте вызова** (загружен? есть функция нужного класса? вызов). Свои вкладки и
пункты модуль gui обслуживает той же процедурой, что чужие — отдельной ветки «если это я» нет. До любого вызова gui
проверяет зону (активность — в поддереве своей GUI-активности), до записи настроек — рубильник
`[operator].allow_meta_edit`. Нет функции — `no_function`; функция упала — `failed` с текстом без стека (для меню —
ещё WARNING `gui.menu_click_failed`). Состояние меню модули отвечают параллельно, каждый — уведомлением `menu_state` по
готовности, не дольше `[menu].state_timeout_s` реального времени (ответ модуля — срок внешней для gui среды)."""
from kernel.activities.errors import ActivityNotFoundError
from kernel.entities.identifiers import AgentActivityId, Identifier, IdentifierError, RoomId, ToolActivityId
from kernel.modules import FUNCTION_ASYNC
from kernel.notifications import SEVERITY_WARNING
from sync.async_floor import AsyncManualResetEvent

from modules.gui import state
from modules.gui.server import channel
from modules.gui.server.commands import FUNCTION, Refused

ACTIVITY_KINDS = (AgentActivityId, ToolActivityId, RoomId)
SETTINGS_GET = 'gui_activity_settings_get'
SETTINGS_SET = 'gui_activity_settings_set'
MENU_STATE = 'gui_activity_menu_state'
MENU_CLICK = 'gui_activity_menu_click'
PALETTE_ITEMS = 'gui_palette_items'
PALETTE_TARGETS = 'gui_palette_targets'


def contributions():
    from modules.gui.contributions.scan import Contributions
    return state.CONTRIBUTIONS if state.CONTRIBUTIONS is not None else Contributions()


def localized(bank, language):
    """Текст из банка языков на язык окна; нет — английский; нет и его — первый."""
    if not bank:
        return None
    return bank.get(language) or bank.get('en') or next(iter(bank.values()))


class Contracts:
    def __init__(self, ctx, server):
        self._ctx = ctx
        self._server = server

    def register(self, commands):
        for name, handler in (('activity_tabs', self.activity_tabs), ('activity_settings_get', self.settings_get),
                              ('activity_settings_set', self.settings_set),
                              ('activity_menu_groups', self.menu_groups), ('activity_menu_state', self.menu_state),
                              ('activity_menu_click', self.menu_click), ('palette_list', self.palette_list),
                              ('palette_items', self.palette_items), ('palette_targets', self.palette_targets),
                              ('about', self.about), ('announcements', self.announcements)):
            commands.add(name, FUNCTION, handler)

    # --- зона и процедура ---

    def activity(self, value):
        """Аргумент-активность → id в зоне своей GUI-активности; иначе отказ."""
        try:
            activity_id = Identifier.parse(str(value), expected=ACTIVITY_KINDS)
        except IdentifierError:
            raise Refused('activity_gone') from None
        try:
            info = self._ctx.kernel_get_activity_info_atomic(activity_id)
            room = info.room_id
            while room is not None:
                if room == self._server.room_id:
                    return activity_id
                room = self._ctx.kernel_get_activity_info_atomic(room).room_id
        except ActivityNotFoundError:
            raise Refused('activity_gone') from None
        raise Refused('out_of_zone')

    def context(self, command):
        """`context` функций договора (арх gui §8): кто и откуда действует."""
        settings = state.SETTINGS
        return {'gui': self._server.activity_id.value, 'user': command.user, 'session': command.session.id,
                'language': command.language, 'frontend': 'web',
                'operator': {'allow_meta_edit': settings.operator.allow_meta_edit}}

    def has_function(self, module, name):
        """Шаги 1–2 процедуры: модуль загружен, функция есть и асинхронная."""
        if not self._ctx.kernel_module_exists_atomic(module):
            return False
        return any(info.name == name and info.function_class == FUNCTION_ASYNC
                   for info in self._ctx.kernel_get_module_public_functions_atomic(module))

    def accepts_action(self, module, name):
        """Принимает ли функция контекст действия пользователя (именованный параметр `action` в её сигнатуре)."""
        for info in self._ctx.kernel_get_module_public_functions_atomic(module):
            if info.name == name:
                names = [part.strip().lstrip('*').split('=')[0].split(':')[0].strip()
                         for part in info.signature.strip('()').split(',')]
                return 'action' in names
        return False

    async def call(self, module, name, *args, action=None):
        """Процедура целиком: нет функции — `no_function`; упала — `failed` (текст без стека). `action` — контекст
        действия пользователя: передаётся, только если функция его принимает."""
        if not self.has_function(module, name):
            raise Refused('no_function')
        kwargs = {'action': action} if action is not None and self.accepts_action(module, name) else {}
        try:
            return await self._ctx.kernel_call_module_function_async(module, name, *args, **kwargs)
        except Exception as error:
            # Функция чужого модуля упала: для интерфейса это «вкладка / пункты не работают» с причиной, не поломка gui.
            raise Refused('failed', f'{type(error).__name__}: {error}') from None

    # --- вкладки ---

    async def activity_tabs(self, args, command):
        language = command.language
        return {'tabs': [{'module': tab.module, 'tab': tab.tab, 'title': localized(tab.title, language),
                          'for': list(tab.for_), 'tools': list(tab.tools), 'order': tab.order, 'template': tab.template}
                         for tab in contributions().tabs]}

    def _tab(self, args):
        tab = contributions().tab(args.get('module'), args.get('tab'))
        if tab is None:
            raise Refused('no_tab')
        return tab

    async def settings_get(self, args, command):
        activity_id = self.activity(args.get('activity'))
        tab = self._tab(args)
        value = await self.call(tab.module, SETTINGS_GET, activity_id, tab.tab, self.context(command))
        return {'settings': value}

    async def settings_set(self, args, command):
        activity_id = self.activity(args.get('activity'))
        tab = self._tab(args)
        if not state.SETTINGS.operator.allow_meta_edit:
            raise Refused('floor_off')
        changes = args.get('changes') or {}
        reset = list(args.get('reset') or [])
        value = await self.call(tab.module, SETTINGS_SET, activity_id, tab.tab, changes, reset, self.context(command))
        return {'result': value}

    # --- меню ---

    async def menu_groups(self, args, command):
        return {'groups': [{'module': group.module, 'group': group.group, 'order': group.order,
                            'items': list(group.items)} for group in contributions().menus]}

    async def menu_state(self, args, command):
        activity_id = self.activity(args.get('activity'))
        for entry in args.get('modules') or ():
            module, items = entry.get('module'), list(entry.get('items') or ())
            self._server.spawn(self._menu_state_of(command, activity_id, module, items), f'gui-menu-state:{module}')
        return {}

    async def _menu_state_of(self, command, activity_id, module, items):
        """Ответ одного модуля — уведомлением сессии по готовности; не успел за срок — `timeout`."""
        done = AsyncManualResetEvent(name=f'gui-menu-state:{module}')
        answer = {}

        async def ask():
            try:
                answer['value'] = await self.call(module, MENU_STATE, activity_id, items, self.context(command))
            except Refused as refusal:
                answer['error'], answer['text'] = refusal.reason, refusal.text
            finally:
                done.set()
        self._server.spawn(ask(), f'gui-menu-ask:{module}')
        base = {'activity': activity_id.value, 'module': module}
        if not await done.try_wait_for(float(state.SETTINGS.menu.state_timeout_s)):
            value = dict(base, error='timeout')
        elif 'error' in answer:
            value = dict(base, error=answer['error'], text=answer.get('text'))
        else:
            value = dict(base, **(answer['value'] or {}))
        self._server.broadcaster.send_personal(command.session, channel.notice(None, 'menu_state', value))

    async def menu_click(self, args, command):
        activity_id = self.activity(args.get('activity'))
        module, item_id = args.get('module'), args.get('item')
        item = contributions().menu_item(module, item_id)
        if item is None:
            raise Refused('no_function')
        if 'tool' in item:
            return self._print_item(command, item)
        from modules.gui.server.actions import Action
        action = Action(self._server.calls)
        try:
            error = await self.call(module, MENU_CLICK, activity_id, item_id, self.context(command), action=action)
        except Refused as refusal:
            if refusal.reason == 'failed':
                self._ctx.kernel_notify_atomic(SEVERITY_WARNING, 'gui.menu_click_failed',
                                               {'module': module, 'item': item_id})
            raise
        finally:
            action.close()
        if error is not None:
            self._ctx.kernel_notify_atomic(SEVERITY_WARNING, 'gui.menu_click_failed', {'module': module, 'item': item_id})
        return {'error': error}

    def _print_item(self, command, item):
        """Пункт с `tool` (+ `args`): щелчок печатает вызов лентой GUI-активности; итог — `command_result`."""
        tool = item['tool']
        arguments = tuple((str(name), str(value)) for name, value in dict(item.get('args') or {}).items())

        async def run():
            outcome = await self._server.calls.run(tool, arguments)
            value = {'request': command.request_id, 'status': outcome.status, 'reason': outcome.reason,
                     'text': outcome.text, 'value': {'activity': outcome.activity} if outcome.activity else None}
            self._server.broadcaster.send_personal(command.session, channel.notice(None, 'command_result', value))
        self._server.spawn(run(), f'gui-menu-tool:{tool}')
        return {'error': None, 'accepted': True}

    # --- палитры ---

    async def palette_list(self, args, command):
        language = command.language
        return {'palettes': [{'module': item.module, 'palette': item.palette, 'title': localized(item.title, language),
                              'help': localized(item.help, language), 'hint': localized(item.hint, language),
                              'icon': item.icon, 'icon_type': item.icon_type, 'order': item.order,
                              'color': item.color} for item in contributions().palettes]}

    def palette_of(self, args):
        palette = contributions().palette(args.get('module'), args.get('palette'))
        if palette is None:
            raise Refused('no_palette')
        return palette

    async def palette_items(self, args, command):
        palette = self.palette_of(args)
        return {'items': await self.call(palette.module, PALETTE_ITEMS, palette.palette, self.context(command))}

    async def palette_targets(self, args, command):
        palette = self.palette_of(args)
        candidates = []
        for value in args.get('candidates') or ():
            try:
                candidates.append(self.activity(value))
            except Refused:
                continue                                    # вне зоны или умер — не кандидат
        value = await self.call(palette.module, PALETTE_TARGETS, palette.palette, args.get('item'), candidates,
                                self.context(command))
        allowed = {item.value for item in candidates}
        answer = [getattr(item, 'value', item) for item in (value or {}).get('allow', ())]
        return {'allow': [item for item in answer if item in allowed]}

    # --- о модулях ---

    async def about(self, args, command):
        language = command.language
        found = contributions()
        lines = {}
        for module, line in found.subtitles:
            lines.setdefault(module, []).append(localized(line, language))
        modules = [{'module': item.module, 'title': localized(item.title, language),
                    'summary': localized(item.summary, language), 'lines': lines.pop(item.module, [])}
                   for item in found.about]
        modules += [{'module': module, 'title': None, 'summary': None, 'lines': rest} for module, rest in lines.items()]
        return {'modules': modules}

    async def announcements(self, args, command):
        language = command.language
        return {'lines': [localized(line, language) for _, line in contributions().announcements]}
